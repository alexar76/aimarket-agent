# Changelog

Notable changes to `aimarket-agent`. Earlier releases: the git history.

## 2.6.3 — 2026-12-31

### Fixed
- **The first examples work as written.** The README, the three guides and the command's own help showed
  `run "translate spec to 5 languages + legal review"` and `invoke prod-translate/translate.multi@v2`. No hub sells
  that capability; `run` took the first match for those words, sent it the phrase as text, and printed a line with a
  tick, $0 and no verified receipt. They now show a free-trial call of one named capability with the input it
  documents, `gaia.gateway/gaia.weather.read@v1` for Berlin, run against the live hub on 31 December 2026: a signed
  reading, `receipt signed, verified=True`, $0.
- The docs say what `run` does: it takes the hub's first match and sends it `{"text": task}`, which suits capabilities
  that take free text.

### Changed
- `aimarket-agent run` needs a task. It had a default, the translation phrase above.

## 2.6.2 — 2026-11-03

### Fixed
- **A2A: the answer to a paid task was checked against the wrong hub.** `pay_x402()` and `resume()` resolved the
  signing hub from the task that was waiting for payment, which carries no receipt artifact or capability metadata.
  They now resolve it from the completed answer, as `get_task()` already did.
