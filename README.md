# Scoremark

**Print-safe forensic attribution for digital sheet music.**

Scoremark is a self-hosted Django application that personalizes finished music-score PDFs and helps identify redistributed copies from an intact PDF or a full-page screenshot. It keeps the score readable: buyer attribution and a single authenticated machine-readable mark are placed only in a verified clear page margin, never between staves or over notation.

> Scoremark is attribution tooling, not unbreakable DRM. A determined person can crop page margins or substantially alter a document. The system deliberately favors print quality and musical readability over aggressive watermark coverage.

## Highlights

- Creates a buyer-specific PDF while preserving vector notation, page dimensions, and links.
- Generates a unique `SC-YYYYMMDD-XXXXXX` order ID and records the licensed copy quantity.
- Shows a page-by-page rendered preview before an order is finalized or downloadable.
- Supports compact Code 128 and QR marks in tiny, small, and regular sizes.
- Places marks automatically or at the top, bottom, left-vertical, or right-vertical edge.
- Encodes a random lookup ID and authenticated HMAC tag—never buyer details—in the machine-readable payload.
- Identifies intact PDFs through authenticated metadata and ordinary full-page screenshots through the edge mark.
- Refuses unsafe placement when a selected margin contains score content.
- Searches finalized sales, deletes mistaken records with confirmation, and exports a portable UTF-8 CSV backup.
- Protects the admin area with password authentication, TOTP, recovery codes, and login throttling.
- Removes uploaded investigation evidence immediately and expires source/generated files automatically.

## How it works

1. Upload an unlocked, unsigned final-export PDF.
2. Enter the buyer, purchase date, licensed quantity, and preferred mark settings.
3. Scoremark assigns an order ID and renders a draft across every page.
4. Review the score page by page and adjust size, style, or placement if needed.
5. Approve the preview to record the sale and download the personalized PDF.
6. Later, upload a suspected PDF, PNG, or JPEG to recover and authenticate its lookup ID.

The mark carries a random 63-bit database lookup ID plus a truncated HMAC. The signing secret stays on the server, so the pixels do not expose the buyer or provide enough information to forge another valid mark.

## Recovery limitations

Screenshot recovery is probabilistic. The test suite covers normal-resolution full-page captures, modest rotation, JPEG compression, and simulated print/scan degradation. Cropping away the margins or reducing a page to roughly half resolution can remove too much evidence and should produce an inconclusive result rather than a guessed buyer.

Tiny marks are the least visible, but require clearer or larger captures. Small is the recommended default for a practical balance between print appearance and recovery.

## Quick start

Requirements:

- Python 3.9+
- A staff/admin account
- Redis and PostgreSQL for the production configuration

```bash
git clone https://github.com/austinip/scoremark.git
cd scoremark
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
cp .env.example .env
.venv/bin/python manage.py migrate
.venv/bin/python manage.py createsuperuser
.venv/bin/python manage.py runserver
```

Open `http://127.0.0.1:8000`. On the first successful staff sign-in, Scoremark asks you to enroll an authenticator app and save one-time recovery codes.

Development jobs run in the web process by default. Expired files can be cleaned manually:

```bash
.venv/bin/python manage.py cleanup_expired
```

## Docker deployment

```bash
cp .env.example .env
# Replace every placeholder secret and configure the public host first.
docker compose up --build
```

The Compose stack runs the Django web service, Celery worker, cleanup scheduler, PostgreSQL, and Redis. The shared media volume is intended for a single private server. A managed deployment can use a private S3-compatible bucket through the documented environment variables in `.env.example`.

Before production use:

- Set `PRODUCTION=1` and `DEBUG=0`.
- Generate unique, high-entropy `SECRET_KEY` and `WATERMARK_HMAC_KEY_V1` values.
- Restrict `ALLOWED_HOSTS` and terminate traffic over HTTPS.
- Use encrypted database backups and private object storage with a short lifecycle policy.
- Run migrations before directing traffic to a new release.
- Keep previous HMAC keys configured after rotation so older sold copies remain verifiable.

## Backups and data portability

The **Sold copies** page exports every finalized record as a formula-safe UTF-8 CSV, including order information, forensic lookup IDs, mark settings, timestamps, and file hashes. Drafts and signing secrets are excluded.

Back up both of these separately:

1. The database or exported sales CSV, which maps lookup IDs to buyers.
2. Every `WATERMARK_HMAC_KEY_V*` signing key, stored in an encrypted vault.

The CSV alone can preserve attribution records, but pixel tokens cannot be authenticated without the corresponding HMAC key. Deleting a sale also deletes its buyer lookup; an already distributed copy will no longer resolve to that buyer.

## Security and privacy

- Never commit `.env`, databases, generated PDFs, exported sales CSVs, recovery codes, or buyer records.
- Do not paste real buyer data or signing keys into public issues.
- Use a private storage bucket and least-privilege service credentials in production.
- Treat generated personalized PDFs as customer data.

If you discover a security issue, contact the maintainer privately rather than opening a public issue with exploit details or customer information.

## Verification

```bash
.venv/bin/python manage.py check
.venv/bin/python manage.py test
.venv/bin/pip check
```

The synthetic score fixture exercises staff lines, notes, text, and dense systems. Tests cover token tampering, TOTP replay protection, authentication enforcement, draft preview and approval, sales export/deletion, configurable edge marks, page preservation, intact-PDF attribution, common screenshot transformations, and unrelated-image rejection.

## Technology

- Django, Celery, PostgreSQL, and Redis
- PyMuPDF for PDF inspection, rendering, and post-processing
- OpenCV and zxing-cpp for screenshot and barcode recovery
- ReportLab and qrcode for vector/raster machine marks

## License

Scoremark is licensed under the [GNU Affero General Public License v3.0](LICENSE).

AGPLv3 is intentional: Scoremark is a network application, and the license requires modified hosted versions to make their corresponding source available to users. It also aligns with the AGPL licensing of PyMuPDF used by this project. Review the licenses of all dependencies and obtain any required commercial licenses before offering a proprietary distribution or service.

Copyright © 2026 Austin Yip.
