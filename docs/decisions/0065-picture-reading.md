# 0065 — Picture reading: the business's description plus an optional AI reading

Status: accepted · 2026-12-11

## Context
The assistant never sees a picture, only text about it. The founder decided that every picture carries two texts:
- **the business's own description**, written when it uploads the picture and editable at any time;
- **an AI reading**, written in the background by a vision model. There is no vision key yet; it will come later.

The AI reading must be non-blocking: everything works without it.

## Options
1. Read the picture during the upload request. Rejected: it slows the upload and fails it when the model is down.
2. **Read it in the background on the agent part, which already holds the model keys (chosen).**
3. Read it at send time. Rejected: it adds latency to a reply and pays again for every send.

## Decision
- **Data:** migration 0045 adds to `media_images`:
  - `ai_description` (≤1,000 characters);
  - `ai_status`: `pending`, `done`, `failed`, or `off` (no key);
  - `ai_model`, `ai_error`, `ai_attempts` and `ai_described_at`;
  - `ai_fits_note`: false when the business's words seem to describe something else;
  - `ai_unsuitable`: true for a blank picture, a chat screenshot or personal details.
- **Flow:**
  - An upload, or a change to the description, emits `picture.added`.
  - The `describe_picture` job (`vision.PictureReader`, queue `owner.notifications` on the agent part) reads the bytes from S3 or the database and asks the model.
  - It retries a passing failure up to 3 times, then gives up quietly.
- **Seam:** `vision.Describer`.
  - `openai_compat` sends the picture as a data URL to any OpenAI-compatible endpoint that accepts images. The provider never needs to reach our storage.
  - `NoVision` is used when no key is set.
  - The prompt is versioned (`picture.v1.md`), and the version is stored with each reading.
- **The key added later:** the recovery sweep re-requests every picture marked `off`, plus any `pending` picture whose job was lost, but only while a key is set.
- **The assistant** is told `"<business description> (what it shows: <AI reading>)"` for every picture it sends, the welcome picture included. The same text goes into the history, so it knows what the customer has already seen.
- **Unsuitable pictures** are never sent, and the app says why. A description that does not seem to match gets a gentle "please check" in the app; the business's words are never overwritten.
- **Deployment check:** `picture reading` only reports. When off, it says so. With a key, it reads a generated test picture and, if that fails, reports without blocking.
- **Welcome picture repeats** (ADR 0064 update, founder's call): a customer is welcomed again when they have had no reply from the business for 3 days (`WELCOME_AGAIN_AFTER`). Within that gap, never twice.

## Consequences
- New settings, on the agent part: `VISION_PROVIDER`, `VISION_BASE_URL`, `VISION_API_KEY` and `VISION_MODEL`.
- With `MEDIA_STORAGE=s3` the agent part also needs read access to the bucket.
- Cost: one vision call per upload or description change, with no further calls at send time.

## How to revisit
- To use a different provider or model, change `VISION_*` settings. A non-OpenAI-format provider is a new `Describer`.
- To move to a stricter policy (hold a picture until it is read), check `ai_status='done'` in `_choose_pictures`. The founder has chosen non-blocking.
