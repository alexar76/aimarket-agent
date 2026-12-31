"""AIMarketAgent — The reference consumer for Protocol v2.

Encapsulates the full autonomous cycle:
    discovery → channel open → invoke (safety-gated) → settle → bill of materials.

Lightweight: only httpx + cryptography dependencies. No FastAPI, no database.
Designed to be pip-installed by any AI agent runtime.
"""

from __future__ import annotations

import json
import os
import sys
import time
from typing import Any

import httpx

from aimarket_agent.mandates import JobContext, Mandate
from aimarket_agent.receipts import OriginVerifiers

# Pay-on-Verified: verification envelope statuses that end a verdict poll.
# Anything else ("pending", a transport hiccup) keeps the poller going.
_VERIFY_TERMINAL_STATUSES = ("settled", "refunded", "skipped")
# A hub with an appeal window (AIMARKET_APPEAL_WINDOW_S) first answers with a PROVISIONAL
# verdict: the money stays held until the window closes or a second verifier rules. These
# are the states of that interval — a verdict, but not yet an outcome.
_VERIFY_PROVISIONAL_STATUSES = ("provisional", "appealed", "appeal_verifying", "finalizing")

# The 403s of aimarket-protocol/mandates.md §7: refusals of the authority behind a call,
# which must not be reported as a content-safety block.
_PROTOCOL_403 = frozenset({
    "mandate_invalid", "mandate_scope", "job_invalid", "job_limit", "owner_authorization_required",
})


def _is_protocol_refusal(body: object) -> bool:
    return isinstance(body, dict) and body.get("error") in _PROTOCOL_403


class AIMarketAgent:
    """Reference consumer for AIMarket Protocol v2.

    Usage:
        agent = AIMarketAgent(base_url="https://modelmarket.dev", sandbox_visitor="my-first-agent-01")
        result = agent.invoke_single(
            "gaia.gateway", "gaia.weather.read@v1", {"city": "Berlin"},
            source_hub="https://iot.modelmarket.dev")
        print(result["output"]["reading"]["values"])
    """

    def __init__(
        self,
        base_url: str,
        budget: float = 3.0,
        timeout: float = 120.0,
        affiliate_id: str = "",
        verify_receipts: bool = True,
        api_key: str = "",
        mandate: Mandate | None = None,
        sandbox_visitor: str = "",
    ):
        self.base_url = base_url.rstrip("/")
        self.budget = budget
        # How single invokes pay, in order of preference: a mandate (the agent holds its own
        # key and the owner's limits; it never sees the owner's API key — mandates.md §5), a
        # credits API key, the hub's free trial (a stable visitor id, no payment), or a payment
        # channel opened per call.
        self.api_key = api_key
        self.mandate = mandate
        # The free trial tier existed on the hub since 3.15 and was reachable from aimarket-mcp,
        # never from this SDK: a stranger following the README got a bare 402 on the first
        # invoke. A visitor id (8-64 chars, letters/digits/-/_) stands in for payment; the hub
        # publishes the allowance in /.well-known/ai-market.json (free_trial).
        self.sandbox_visitor = sandbox_visitor or os.environ.get("AIMARKET_SANDBOX_VISITOR", "")
        self.timeout = timeout
        self.affiliate_id = affiliate_id
        # When True, each invoke receipt is cryptographically verified against the
        # Ed25519 key of the party that SIGNED it — the hub for a capability it serves
        # itself, the provider for a federated one. Failures are surfaced in the result
        # as receipt_verified / receipt_verify_reason, never raised.
        self.verify_receipts = verify_receipts
        self.session = httpx.Client(timeout=timeout)
        # Keys are resolved per origin and cached. Before 2.2.0 there was a single
        # verifier built from the hub's well-known document and applied to everything,
        # which reported invalid-signature for every federated capability — 42 of the 47
        # on modelmarket.dev — on receipts that were valid.
        # A lambda, not `self.session`. `.session` is a public, replaceable attribute — the
        # only way a caller can inject an instrumented, retrying or mock client — and passing
        # the object bound it permanently, so a swap left key lookups on the discarded client
        # and every receipt came back `receipt_verified: False, no-origin-key`.
        self._verifiers = OriginVerifiers(self.base_url, lambda: self.session)
        # channel_id -> one-time debit secret, captured at open and sent on invoke.
        self._channel_secrets: dict[str, str] = {}

    def _url(self, path: str) -> str:
        return f"{self.base_url}{path}"

    def _open_channel(self) -> str:
        """Try to open a payment channel; return channel_id or "" if hub has no channels plugin."""
        try:
            ch = self.session.post(
                self._url("/ai-market/v2/channel/open"),
                json={"deposit_usd": self.budget, "tx_hash": f"agent-{int(time.time())}"},
            )
            if ch.status_code == 404:
                return ""  # channels plugin not installed on this hub
            ch.raise_for_status()
            channel = ch.json().get("channel") or {}
            channel_id = channel.get("channel_id", "")
            # Capture the one-time debit secret so invoke can present it via
            # X-Payment-Channel-Secret (required by secure channels; else 402).
            secret = channel.get("channel_secret")
            if channel_id and secret:
                self._channel_secrets[channel_id] = secret
            return channel_id
        except Exception:
            return ""

    def _close_channel(self, channel_id: str) -> dict[str, Any]:
        if not channel_id:
            return {"skipped": "no channel was opened"}
        try:
            r = self.session.post(
                self._url("/ai-market/v2/channel/close"),
                json={"channel_id": channel_id, "settle_tx_hash": f"agent-settle-{channel_id}"},
            )
            r.raise_for_status()
            return r.json().get("settlement") or {}
        except Exception:
            return {"error": "settle failed"}

    def run(self, task: str, verify: dict[str, Any] | None = None) -> dict[str, Any]:
        """Execute the full autonomous cycle for *task*.

        Pass *verify* (e.g. ``{"requested": True}``) to opt every invoke into
        Pay-on-Verified settlement — it is sent as the invoke body's ``verify``
        key, with ``intent`` defaulting to the task itself. Omitted entirely
        when not requested, so older hubs see an unchanged body.

        Returns bill-of-materials dict with all receipts.
        """
        result: dict[str, Any] = {"task": task, "ok": False}

        verify_block: dict[str, Any] | None = None
        if verify:
            verify_block = dict(verify)
            verify_block.setdefault("intent", task)

        # ── Phase 1: Discovery ──────────────────────────────────
        try:
            wk = self.session.get(self._url("/.well-known/ai-market.json"))
            wk.raise_for_status()
        except Exception as exc:
            return {**result, "error": f"discovery failed: {exc}"}

        # No verifier is built here any more: the key depends on which capability each
        # step routes to, so it is resolved per step from that step's source_hub.

        # Hub v3 exposes capability discovery via GET /ai-market/v2/search.
        # Older drafts proposed POST /ai-market/discover with a "plan" response —
        # we fall back to v2 search and synthesise a one-step plan per match.
        plan: list[dict[str, Any]] = []
        try:
            search = self.session.get(
                self._url("/ai-market/v2/search"),
                params={
                    "intent": task,
                    "budget": str(self.budget),
                    "limit": "6",
                },
            )
            search.raise_for_status()
            matches = search.json().get("matches") or []
            for m in matches:
                plan.append({
                    "product_id": m.get("product_id", ""),
                    "capability_id": m.get("capability_id", ""),
                    "source_hub": m.get("source_hub", "local"),
                    "draft_input": {"text": task},
                    "est_price_usd": m.get("routed_price_usd") or m.get("price_per_call_usd", 0),
                })
        except Exception as exc:
            return {**result, "error": f"search failed: {exc}"}

        if not plan:
            return {**result, "plan": [], "note": "no matching capabilities"}

        # Cap plan at first match for predictable spend; multi-step DAGs are a
        # future protocol-level feature (pipelines endpoint).
        plan = plan[:1]
        result["plan"] = plan
        result["estimated_total_usd"] = sum(s["est_price_usd"] for s in plan)

        # ── Phase 2: Channel open (optional) ──────────────────
        channel_id = self._open_channel()
        result["channel_id"] = channel_id

        # ── Phase 3: Invoke each step ──────────────────────────
        results: list[dict[str, Any]] = []
        context: dict[str, Any] = {}
        total_spent = 0.0
        all_ok = True

        for step in plan:
            pid = step["product_id"]
            cid = step["capability_id"]
            source_hub = step.get("source_hub", "local")
            inp = dict(step.get("draft_input") or {})
            if context:
                inp.setdefault("context", context)

            headers: dict[str, str] = {}
            if channel_id:
                headers["X-Payment-Channel"] = channel_id
                secret = self._channel_secrets.get(channel_id)
                if secret:
                    headers["X-Payment-Channel-Secret"] = secret
            if self.affiliate_id:
                headers["X-AIMarket-Affiliate"] = self.affiliate_id
            if not channel_id and self.sandbox_visitor:
                headers["X-AIMarket-Sandbox-Visitor"] = self.sandbox_visitor

            payload: dict[str, Any] = {
                "product_id": pid,
                "capability_id": cid,
                "source_hub": source_hub,
                "input": inp,
            }
            if verify_block:
                payload["verify"] = verify_block

            try:
                r = self.session.post(
                    self._url("/ai-market/v2/invoke"),
                    json=payload,
                    headers=headers,
                )
            except Exception as exc:
                results.append({"error": str(exc), "capability_id": cid})
                all_ok = False
                break

            if r.status_code == 403:
                rejection = r.json()
                if _is_protocol_refusal(rejection):
                    results.append({"capability_id": cid, "refused": True, "detail": rejection})
                else:
                    results.append({
                        "capability_id": cid,
                        "safety_blocked": True,
                        "category": rejection.get("category"),
                        "reason": rejection.get("reason"),
                    })
                all_ok = False
                break

            if r.status_code == 402:
                results.append({
                    "capability_id": cid,
                    "payment_required": True,
                    "detail": r.json(),
                })
                all_ok = False
                break

            if not r.is_success:
                results.append({"error": f"HTTP {r.status_code}", "capability_id": cid})
                all_ok = False
                break

            body = r.json()
            price_val = body.get("price_usd", 0) or 0
            total_spent += price_val

            # Verify against the key of the capability's ORIGIN, not the hub's: a
            # federated step's receipt is signed by whoever ran it.
            if self.verify_receipts:
                vr = self._verifiers.verify(body.get("receipt"), source_hub=source_hub)
                body["receipt_verified"] = bool(vr)
                body["receipt_verify_reason"] = vr.reason

            # Pay-on-Verified: surface the hub's "verification" envelope at the
            # top level even when it only rides on the receipt (unsigned field).
            self._surface_verification(body)

            results.append(body)

            if body.get("success"):
                context = body.get("result") or {}
            else:
                all_ok = False
                break

        # ── Phase 4: Settle ─────────────────────────────────────
        settlement = self._close_channel(channel_id)

        # ── Phase 5: Bill of materials ──────────────────────────
        # Lazy import: the package __init__ imports this module first.
        from aimarket_agent import __version__ as agent_version

        bom: dict[str, Any] = {
            "task": task,
            "plan": plan,
            "results": results,
            "settlement": settlement,
            "channel_id": channel_id,
            "total_spent_usd": round(total_spent, 4),
            "all_ok": all_ok,
            "protocol_version": "v2",
            "agent_version": agent_version,
        }

        result["ok"] = all_ok
        result["bill_of_materials"] = bom
        result["total_spent_usd"] = round(total_spent, 4)
        return result

    def discover(self, query: str, limit: int = 8) -> list[dict[str, Any]]:
        """Search for capabilities without invoking."""
        try:
            r = self.session.get(
                self._url("/ai-market/v2/search"),
                params={"intent": query, "budget": str(self.budget), "limit": str(limit)},
            )
            r.raise_for_status()
            return r.json().get("matches") or []
        except Exception:
            return []

    def invoke_single(
        self,
        product_id: str,
        capability_id: str,
        input_payload: dict[str, Any],
        source_hub: str = "local",
        verify: dict[str, Any] | None = None,
        subcontract: dict[str, Any] | None = None,
        job: JobContext | None = None,
    ) -> dict[str, Any]:
        """Invoke a single capability directly.

        Pass *verify* (e.g. ``{"requested": True, "intent": "..."}``) to opt
        the call into Pay-on-Verified settlement — it is sent verbatim as the
        invoke body's ``verify`` key and the hub replies with a
        ``verification`` envelope (poll it with ``wait_for_verification``).
        Omitted entirely when not requested.

        Pass *subcontract* (``{"allowance_usd": 0.005, "max_depth": 1}``) to let the
        provider spend part of your funding on subcontractors; the answer then carries a
        ``subcontracting`` bill of materials (mandates.md §6.2).

        A provider buying something while serving a call passes the *job* the hub handed it
        (``JobContext.from_headers(request.headers)``). With a grant, the purchase is paid
        from the buyer's allowance and nothing else is sent; without one, the provider pays
        its own way and the call is only placed in the job tree.
        """
        payload: dict[str, Any] = {
            "product_id": product_id,
            "capability_id": capability_id,
            "source_hub": source_hub,
            "input": input_payload,
        }
        if verify:
            payload["verify"] = dict(verify)
        if subcontract:
            payload["subcontract"] = dict(subcontract)
        # The exact bytes are signed by a mandate's request proof, so the body is serialized
        # once here and sent as-is.
        raw = json.dumps(payload, separators=(",", ":")).encode("utf-8")
        headers: dict[str, str] = {"Content-Type": "application/json"}
        channel_id = ""
        if job is not None:
            headers.update(job.headers())
        if job is not None and job.funded:
            pass  # paid from the job's allowance; sending another payment is refused
        elif self.mandate is not None:
            headers.update(self.mandate.headers(raw))
        elif self.api_key:
            headers["X-API-Key"] = self.api_key
        elif self.sandbox_visitor:
            # Free trial: no channel is opened; the hub answers with a signed sandbox receipt,
            # and 429 trial_quota_exhausted (402 on a lifetime window) once the allowance is spent.
            headers["X-AIMarket-Sandbox-Visitor"] = self.sandbox_visitor
        else:
            channel_id = self._open_channel()
            if channel_id:
                headers["X-Payment-Channel"] = channel_id

        try:
            r = self.session.post(
                self._url("/ai-market/v2/invoke"),
                content=raw,
                headers=headers,
            )
        finally:
            if channel_id:
                self._close_channel(channel_id)

        if r.status_code == 403:
            rejection = r.json()
            if _is_protocol_refusal(rejection):
                # A mandate or job refusal (mandates.md §7) is not a content-safety verdict:
                # the call was well-formed, the authority behind it was not.
                return {"refused": True, **rejection}
            return {"safety_blocked": True, **rejection}

        body = r.json()
        if r.status_code >= 400 and isinstance(body, dict):
            # The hub's error body (402 payment_required, 429 trial_quota_exhausted, 404 for a
            # federated capability without source_hub) keeps its status, so a caller can say why.
            body.setdefault("http_status", r.status_code)
        if self.verify_receipts and isinstance(body, dict) and body.get("receipt"):
            vr = self.verify_receipt(body.get("receipt"), source_hub=source_hub)
            body["receipt_verified"] = bool(vr)
            body["receipt_verify_reason"] = vr.reason
        if isinstance(body, dict):
            self._surface_verification(body)
        return body

    @staticmethod
    def _surface_verification(body: dict[str, Any]) -> None:
        """Lift the Pay-on-Verified ``verification`` envelope to the top level.

        The hub sends the envelope both in the response body and as an unsigned
        field of the receipt; if only the receipt copy is present (older hub
        builds, trimmed proxies), mirror it up so callers can always read
        ``result["verification"]``. No-op when there is no envelope.
        """
        receipt = body.get("receipt")
        if "verification" not in body and isinstance(receipt, dict) and receipt.get("verification"):
            body["verification"] = receipt["verification"]

    # ── credit accounts and USDC top-ups (hub docs/credits-topup.md) ──────────

    def create_account(self, label: str = "") -> dict[str, Any]:
        """Open a credit account on a hub whose signup is open, and use its key from now on.

        The key is shown ONCE, in this answer; store it. A hub with signup closed answers
        403, and its operator issues keys by hand.
        """
        r = self.session.post(self._url("/ai-market/v2/accounts"), json={"label": label})
        body = r.json()
        if r.status_code == 200 and body.get("api_key"):
            self.api_key = str(body["api_key"])
        return body

    def topup_quote(self, amount_usd: float) -> dict[str, Any]:
        """Ask to buy ``amount_usd`` of credit with USDC. Returns the hub's 402 body — pass it to
        :func:`aimarket_agent.topup.typed_data` to sign — or the hub's refusal."""
        r = self.session.post(self._url("/ai-market/v2/account/topup"),
                              headers={"X-API-Key": self.api_key}, json={"amount_usd": amount_usd})
        return r.json()

    def topup_redeem(self, nonce: str, tx_hash: str) -> dict[str, Any]:
        """Credit a mined top-up payment to the account its offer was quoted for. Safe to repeat;
        a ``payment_not_final`` answer (``retryable``) means wait for confirmations and retry."""
        headers = {"X-API-Key": self.api_key} if self.api_key else {}
        r = self.session.post(self._url(f"/ai-market/v2/topups/{nonce}"), headers=headers,
                              json={"tx_hash": tx_hash})
        return r.json()

    def topup_status(self, nonce: str) -> dict[str, Any]:
        headers = {"X-API-Key": self.api_key} if self.api_key else {}
        return self.session.get(self._url(f"/ai-market/v2/topups/{nonce}"), headers=headers).json()

    def get_verification(self, nonce: str) -> dict[str, Any]:
        """One-shot Pay-on-Verified verdict lookup by receipt nonce (``rcpt_…``).

        Returns the hub body — ``{success, verification, rejection_receipt?,
        receipt?, protocol_version}`` or ``{"success": false, "error":
        "verification_not_found"}`` for an unknown nonce. Transport failures
        come back as ``{"success": False, "error": ...}``, never raised.
        """
        try:
            r = self.session.get(self._url(f"/ai-market/v2/verification/{nonce}"))
            return r.json()
        except Exception as exc:
            return {"success": False, "error": f"verification lookup failed: {exc}"}

    def wait_for_verification(
        self,
        nonce: str,
        initial_backoff_s: float = 2.0,
        max_backoff_s: float = 60.0,
        max_wait_s: float = 0.0,
        until: str = "final",
    ) -> dict[str, Any]:
        """Poll the verdict lookup until the verification envelope resolves.

        ``until="final"`` (default) waits for the settled/refunded outcome — past any
        appeal window. ``until="provisional"`` returns at the first verdict, while it can
        still be appealed (see :meth:`appeal_verification`).

        Backoff doubles from *initial_backoff_s* up to *max_backoff_s* between
        polls. ``max_wait_s=0`` (default) means no overall deadline — mirroring
        the hub's own no-deadline settlement policy; pass a positive value to
        bound the wait, in which case the last (possibly still-pending) body is
        returned on expiry. An unknown nonce returns immediately; transport
        errors keep retrying like a pending verdict.
        """
        deadline = time.monotonic() + max_wait_s if max_wait_s > 0 else None
        backoff = initial_backoff_s
        while True:
            body = self.get_verification(nonce)
            envelope = body.get("verification") if isinstance(body, dict) else None
            if isinstance(envelope, dict) and envelope.get("status") in _VERIFY_TERMINAL_STATUSES:
                return body
            if (until == "provisional" and isinstance(envelope, dict)
                    and envelope.get("status") in _VERIFY_PROVISIONAL_STATUSES):
                return body
            if isinstance(body, dict) and body.get("error") == "verification_not_found":
                return body  # unknown nonce is definitive — retrying won't fix it
            if deadline is not None and time.monotonic() >= deadline:
                return body
            sleep_s = backoff
            if deadline is not None:
                sleep_s = min(sleep_s, max(deadline - time.monotonic(), 0.0))
            time.sleep(sleep_s)
            backoff = min(backoff * 2, max_backoff_s)

    def appeal_verification(self, nonce: str, *, statement: str = "",
                            channel_secret: str | None = None) -> dict[str, Any]:
        """Appeal a provisional Pay-on-Verified verdict to the hub's second verifier.

        Only the party the verdict went against may: the buyer appeals a pass with the
        channel's debit secret (``channel_secret``; the bond is held on that channel), the
        seller appeals a fail with its publisher account's API key (this client's
        ``api_key``; the bond is held on its credits). The outcome lands on
        :meth:`get_verification`. Hub refusals come back as the hub's body, never raised.
        """
        headers: dict[str, str] = {}
        if channel_secret:
            headers["X-Payment-Channel-Secret"] = channel_secret
        elif self.api_key:
            headers["X-API-Key"] = self.api_key
        try:
            r = self.session.post(self._url(f"/ai-market/v2/verification/{nonce}/appeal"),
                                  json={"statement": statement}, headers=headers)
            return r.json()
        except Exception as exc:
            return {"success": False, "error": f"appeal failed: {exc}"}

    def verify_receipt(self, receipt: dict[str, Any], source_hub: str = ""):
        """Verify a single receipt against the key of the party that signed it.

        Pass *source_hub* — the value the catalogue reported for the capability — to
        check a FEDERATED receipt. Omit it (or pass ``"local"``) for one the hub served
        itself. The distinction is not cosmetic: a federated receipt carries the
        provider's signature, so checking it against the hub's key fails on a valid
        receipt. The parameter is optional so existing calls keep working; they simply
        keep asking about the hub.

        Keys are fetched once per origin and cached. Returns a ``receipts.VerifyResult``
        (truthy when verified).
        """
        return self._verifiers.verify(receipt, source_hub=source_hub)

    def close(self) -> None:
        self.session.close()

    def __enter__(self) -> "AIMarketAgent":
        return self

    def __exit__(self, *exc_info: Any) -> None:
        self.close()
