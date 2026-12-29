# Acceptance guide for the Python casebook

**Goal.** Reproduce a failed import and inspect the corrected totals, the single queued event and six synthetic invoices. You can run the whole exercise without a wallet, API token or customer record. A fresh container build needs access to the official Python image. The demo itself uses bundled inputs.

## 1. Start the server

Choose one option in a checkout of this repository.

### Local Python

```sh
python casebook.py --serve
```

### Docker

```sh
docker build -t pyfeed-casebook:local .
docker run --rm --name pyfeed-casebook --read-only --tmpfs /tmp:rw,noexec,nosuid,size=16m -p 127.0.0.1:8765:8765 pyfeed-casebook:local
```

The container uses an unprivileged user. Only its temporary directory needs to be writable for the SQLite replay. The container listens on its own network interfaces. Keep the host mapping on loopback. This is a local demo without authentication. Do not expose it on a public host.

## 2. Check the result

Run this from the same checkout in a second terminal.

```sh
python verify_api.py --wait 15
```

With Docker you can also run `docker exec pyfeed-casebook python verify_api.py` without installing Python on the host. Expect seven PASS lines and exit 0. A mismatch exits nonzero. The script uses loopback directly, checks JSON content types and compares parsed results to [report.json](report.json).

| Request | Expected response | What I would check before release |
| --- | --- | --- |
| GET /health | 200, status ok | The HTTP process is up. This endpoint does not check an upstream provider. |
| GET / | 200, four route paths | Only the documented operations are listed. |
| GET /v1/pipeline | 200, 60 heights, 226,616 aggregate transactions | Resume at height 840000. Replay a page without publishing twice. The fault copy has 59 unique heights and a shortfall of 722. |
| GET /v1/webhooks | 200, one queued job | Simulated 429, 503 and 200 responses occur at 0, 3 and 5 seconds. The uncertain outcome goes to Review. |
| GET /v1/payments | 200, matched count rises from 2 to 4 | The extra 0.000001 remains visible. No transfers are sent. |
| GET /missing | 404, JSON error | A missing route does not expose files. |
| POST /v1/payments | 501 | The standard library server leaves writes unimplemented. |

## 3. Investigate or stop

- **Wrong totals.** Compare the source CSV to the [SQL and checkpoint notes](FIELDNOTES.md). Run `python -m unittest -v` and `python casebook.py --json`. Investigate the first mismatch before changing any reference output.
- **Port occupied.** Start Python with `--port 8766` or change the host mapping to `127.0.0.1:8766:8765`. Then pass `--port 8766` to the host verifier.
- **Read-only database error.** Ensure the container has the temporary mount shown above. No persistent database is required.
- **Shutdown.** Press Ctrl+C in the server terminal or run `docker stop pyfeed-casebook`. A restart recomputes the bundled exercise. The CLI startup simulates the restart with one file-backed temporary database, while a new container does not retain earlier state.

[See CI results](https://github.com/PanDevWeb3/python-backend-casebook/actions/workflows/ci.yml) · [Review the tests](test_casebook.py) · [Return to the casebook](README.md)
