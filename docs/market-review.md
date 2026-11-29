# Publish the Cred-X market review

The ChatGPT task researches India's markets at 06:00 Asia/Kolkata every calendar day. The dashboard reads immutable editions from the production database. The publication authority is the fixed market-review-receipts branch of tarunxt/investment-engine. Only the date and SHA-256 digest go to GitHub. Report text, tracker URLs, user data and credentials stay out of the repository. Normal publication takes no code deployment or broker action.

## Build an edition

Run `python scripts/market-review.py contract` from a checkout with Pydantic 2 installed. This prints the exact JSON schema, column order and required labels. Use UTF-8 plain JSON. Dates are YYYY-MM-DD. Use an explicit timezone offset for cutoff, a separately dated last completed cash session, and a numbered sources array with publisher, title, direct HTTP(S) URL and publication or observation timing. Identify date-only sources honestly. Label point-in-time prices and expiry series.

Every section is a list of objects with ordered string cells and 1-based source numbers, for example `{"cells":["Nifty 50","Unavailable","Unavailable"],"sources":[]}`. Include each section in the contract. For indices give signed percent returns with a percent sign. In breadth give integer counts or null and the universe. Separate facts, market expectations and inferences using the designated fields and columns. Enter three ordered themes and three ordered risks in their dashboard cells. The levels and dashboard are analytical views. If an observation cannot be verified, use “Unavailable” with a short reason. For derivatives and stocks, an unavailable row is preferable to an invented catalyst. Source the facts behind analytical rows. Keep individual cells concise.

## Publish and verify

1. Check the date-specific public receipt first. If the edition already exists, verify against the retained digest and reconcile its tracker result; never replace it.
2. Save the exact edition bytes privately as `CredX_Market_Review_YYYY-MM-DD.json` for retry recovery. Run `python scripts/market-review.py check FILE`. If a hash already exists for this date, recover the identical saved bytes and compare hashes before proceeding.
3. With the connected GitHub account, create `receipts/YYYY-MM-DD.sha256` on branch `market-review-receipts` in `tarunxt/investment-engine`, containing the digest and one newline. Only create the receipt after validation. If a concurrent write wins, compare it and reuse only an identical digest.
4. Run `python scripts/market-review.py publish FILE` with those exact bytes. It posts via HTTPS and separately reads the date and digest back. Transient failures are retried, including GitHub CDN propagation. An identical repeat returns the original publication time. A conflicting edition returns 409.
5. Read the matching date header in the designated Task Status workbook. Locate the task by name, update only its dated result and note with publication timestamp, receipt and dashboard link. Set Completed only after independent receipt readback. If the day's header is missing, follow the tracker's paired daily-column pattern and preserve prior history. Read back the cell. A partial run should say which step still needs recovery.

The dashboard URL is `https://cred-x.in/console/dashboard?tab=market-review&date=YYYY-MM-DD`. Signed-in users can search stock, theme or date and step between saved editions. Public verification at `https://api.cred-x.in/dashboard/market-reviews/receipts/YYYY-MM-DD` returns date, digest and publication time only.

An on-demand run before 06:00 IST uses its actual cutoff, a privately retained filename ending in _early.json, the .early.sha256 receipt file printed by check, and the receipt query ?slot=early. The regular 06:00 run uses its original filename, digest path and daily receipt. The dashboard shows the early edition until the regular edition arrives. Each slot is immutable. Record early test success in the tracker note and leave the scheduled daily result pending until its own receipt exists.
