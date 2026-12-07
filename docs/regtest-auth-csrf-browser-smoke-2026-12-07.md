# Fresh extension-state regtest browser smoke: login and CSRF (2026-12-07)

Against `main` at `a7539e2` in installed Specter Desktop v2.4.0, a disposable Specter data directory was prepared by copying the existing regtest wallet, device and node configuration, **not** copying any extension storage. Bitcoin Core 0.21.1 on regtest had the existing wallet loaded (two previously confirmed real outputs). The disposable directory set Specter authentication to `passwordonly` with a test-only password; Flask reported `LOGIN_DISABLED=False` and `WTF_CSRF_ENABLED=True`. The server bound localhost port 18556. This is a fresh **extension preference** state, not a newly created Bitcoin wallet or clean Specter install.

Playwright/Chromium observations (browser script exit 0):

- An anonymous GET of `/svc/realized_price/wallet/realized_probe/realized-price` landed at `/auth/login?next=...`; the protected UTXO table was not shown. After entering the test password, the wallet tab rendered `Enable local display preference`, without the UTXO valuation table: display off by default in this new extension data directory.
- Anonymous POST and authenticated POST without `csrf_token`, both attempting `action=display&enabled=on`, returned 302 in this Specter configuration. A subsequent authenticated browser reload still showed the display off and no UTXO table; these requests did not enable it. Specter's CSRF handling redirects instead of necessarily returning HTTP 403, so **302 alone is not the security assertion**.
- Clicking the rendered enable button in the authenticated browser (the form includes Specter's real CSRF token) enabled the preference and revealed the UTXO section. Thus the same action succeeds when logged in with a valid form token.

This test reused a local wallet and node and did not verify a clean wallet creation, alternative users, provider egress, live historical market rates, reorgs, or production reverse-proxy behavior. The one-off harness/scripts and password live outside the repository in a disposable local workspace. No price data or credentials are committed.
