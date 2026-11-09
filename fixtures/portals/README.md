# Portal HTML fixtures

Reviewed, synthetic snapshots of the ADEK eSIS, ADEK PASS, MoE SPEA and
Phoenix Rise forms. They contain **no student data**. The DOM sinker
(`integrations/dom_sinker/mapper.py`) resolves canonical fields against them
with `_DOMCollector`, verifies by read-back, and never clicks Save;
`test_dom_sinker.py` and `test_agent_tools.py` assert `save_clicked: false`.

Do not drive a live portal from CI or the stage. Refresh a snapshot only via
the M7 §7.6 staff-run capture: staff log in with their own credentials, save
the page, strip any student data, review the diff, bump the selector
`profile_version`, and re-run `test_dom_sinker.py` against both the old and new
fixture. Never store credentials in the repo.
