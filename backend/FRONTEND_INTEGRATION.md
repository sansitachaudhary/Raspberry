# Frontend integration: auth, student verification and admin review

This guide covers the Backend 1 endpoints: sign-up and sign-in, student verification
(institutional email OTP or ID card) and the admin review queue. Every example below is a
real response captured from the running API with the demo seed data.

Pantries, catalogue, orders and receipts are in `BACKEND2_GUIDE.md`.

- Base URL: `http://localhost:8000/api/v1` (`VITE_API_BASE_URL`)
- Interactive docs: `http://localhost:8000/docs`
- Every request except register, login and `GET /universities` needs
  `Authorization: Bearer <access_token>`.

---

## 1. Run it locally

```bash
cd backend
alembic upgrade head
python scripts/seed_demo.py           # universities, pantries, products, demo accounts
python scripts/seed_verification.py   # student registry + pantry manager
uvicorn app.main:app --reload --port 8000
```

`backend/.env` needs `APP_ENV=development` and `EMAIL_DEBUG=true`. Then the email OTP is
returned in the API response as `dev_otp` instead of being emailed.

Demo accounts (password `password123` for all):

| Account | Role / state |
| --- | --- |
| `arjun.sharma@gbu.ac.in` | student, verified |
| `ananya.verma@gbu.ac.in` | student, pending |
| `rohan.mehta@gbu.ac.in` | student, rejected |
| `kavya.ops@campuspantry.demo` | admin |
| `meera.manager@campuspantry.demo` | pantry manager |
| `ramesh.pantry@campuspantry.demo` | attendant |

Free registry identities (register with these to test ID cards):

| University | Enrollment no. | Name on registry | ID card result |
| --- | --- | --- | --- |
| GBU | `GBU2026001` | Test Student | verified (if the card shows this name) |
| GBU | `GBU2026002` | Priya Singh | verified (if the card shows this name) |
| GBU | `GBU2020001` | Old Graduate | rejected: course has ended |
| Amity | `A2026001` | Neha Gupta | verified (if the card shows this name) |
| any | any other number | (none) | under review (an admin decides) |

Make a test card: `python scripts/make_test_id_card.py "Test Student" GBU2026001 card.png`

---

## 2. The verification flow

```
register ──► status "pending"
               │
               ├─ email ends with the university's domain?
               │     └─ yes ─► request OTP ─► enter 6 digits ─► "verified"
               │
               └─ otherwise (or as well) ─► upload ID card photo
                     ├─ card matches the registry      ─► "verified"      (instant)
                     ├─ can't be sure / not in registry ─► "under_review" ─► admin approves or rejects
                     └─ doesn't match / course ended   ─► "rejected"      (can retry while attempts remain)
```

A student can shop once `verification_status` is `"verified"`, by either method. Verification
expires after a year, or earlier if the registry says the course ends sooner; the status then
becomes `"expired"` and the student verifies again.

Statuses: `pending`, `under_review`, `verified`, `rejected`, `expired`.

Which screen to show, from `GET /students/status`:

| `status` | Show |
| --- | --- |
| `pending` | Verification options. Offer email OTP only if the user's email ends with the university's `email_domain` (from `GET /universities`); always offer ID card upload. |
| `under_review` | "Your ID card is being checked by an admin." No upload button. |
| `verified` | Normal app. Optionally show `valid_until`. |
| `rejected` | `rejection_reason`, plus the upload button again if `attempts_remaining > 0`. |
| `expired` | "Your verification has expired", plus the verification options. |

---

## 3. Endpoints

### `GET /universities` (public)

Optional `?search=` filters by name. Use it for the sign-up university and hostel pickers.

```json
{
  "items": [
    {
      "id": 1,
      "name": "Gautam Buddha University",
      "short_name": "GBU Greater Noida",
      "city": "Greater Noida, UP",
      "email_domain": "gbu.ac.in",
      "hostels": [{ "id": 2, "name": "Aryabhatta Hostel" }, { "id": 1, "name": "Swami Vivekananda Hostel" }]
    }
  ]
}
```

`email_domain` can be `null`: that university has no email verification, so offer ID card only.

### `POST /auth/register` (public) → `201`

```json
{
  "name": "Priya Singh",
  "email": "priya.singh@gbu.ac.in",
  "password": "password123",
  "university_id": 1,
  "hostel_id": 1,
  "student_roll_no": "gbu2026002"
}
```

Rules: name at least 2 characters, password at least 8, `hostel_id` may be `null` but must belong
to the chosen university. The roll number is trimmed and upper-cased by the server. Everyone
registers as `student`; a `role` field is ignored.

Response (the same shape as login, so the user is signed in straight away):

```json
{
  "student": {
    "student_id": 4,
    "university_id": 1,
    "hostel_id": 1,
    "enrollment_number": "GBU2026002",
    "verification_status": "pending",
    "verification_method": null,
    "verification_valid_until": null,
    "institutional_email_verified": false,
    "rejection_reason": null
  },
  "access_token": "eyJ...",
  "token_type": "bearer",
  "expires_in": 3600,
  "user": {
    "user_id": 7,
    "name": "Priya Singh",
    "email": "priya.singh@gbu.ac.in",
    "role": "student",
    "is_active": true,
    "created_at": "2026-12-08T19:18:32.789069+05:30"
  },
  "verification_status": "pending"
}
```

| Error | When |
| --- | --- |
| `409` "An account with this email already exists" | email taken (case-insensitive) |
| `409` "This enrollment number is already registered" | roll number taken at this university |
| `400` | unknown university, or hostel from another university |
| `422` | validation (see section 4) |

### `POST /auth/login` (public)

Body: `{ "email": "...", "password": "..." }`. Same response as register. Staff accounts get
`"student": null` and `"verification_status": null`; route them by `user.role`
(`admin`, `pantry_manager`, `attendant`).

| Error | When |
| --- | --- |
| `401` "Invalid email or password" | wrong email **or** password (deliberately the same message) |
| `403` "This account has been deactivated" | account disabled |

### `GET /auth/me`

Returns `{ student, user, verification_status }` (as above, without the token). Call it after a
reload or to refresh the profile. `401` means the token is missing, expired or the account was
deactivated: sign the user out.

### `GET /students/status` (student)

```json
{
  "status": "pending",
  "rejection_reason": null,
  "institutional_email_verified": false,
  "verification_method": null,
  "valid_until": null,
  "attempts_used": 0,
  "attempts_remaining": 5,
  "document_review_status": null,
  "document_rejection_reason": null,
  "document_submitted_at": null
}
```

After a rejected ID card:

```json
{
  "status": "rejected",
  "rejection_reason": "The card does not match your registered details",
  "institutional_email_verified": false,
  "verification_method": null,
  "valid_until": null,
  "attempts_used": 1,
  "attempts_remaining": 4,
  "document_review_status": "rejected",
  "document_rejection_reason": "The card does not match your registered details",
  "document_submitted_at": "2026-12-08T19:19:01.040897+05:30"
}
```

`attempts_remaining` counts ID card uploads (5 in total). `verification_method` is
`"institutional_email"` or `"id_card"` once verified.

### `POST /students/verify/email/request` (student)

No body. Sends a 6-digit code to the account email.

```json
{
  "message": "Verification code sent",
  "sent_to": "p**********@gbu.ac.in",
  "expires_in_seconds": 600,
  "dev_otp": "757819"
}
```

`dev_otp` is only filled in local development (`APP_ENV=development` + `EMAIL_DEBUG=true`);
in production it is `null` and the code arrives by email. Show `sent_to` and a 10-minute timer.

| Error | When / what to show |
| --- | --- |
| `400` "Your account email is not a @gbu.ac.in address. Please upload your student ID card instead." | email doesn't match the university domain: switch to ID card |
| `400` "Email verification isn't available for your university..." | university has no email domain: switch to ID card |
| `409` "You are already verified" | refresh status |
| `429` "Please wait 60s before requesting a new code" | disable "Resend" for the seconds in the message |
| `429` "Too many incorrect codes. Try again in Ns" | account locked for 15 minutes after 5 wrong codes |
| `503` "Verification email could not be delivered..." | email server problem: ask to try later or use ID card |

### `POST /students/verify/email/confirm` (student)

Body: `{ "otp": "757819" }` (exactly 6 digits). On success returns the student profile with
`"verification_status": "verified"`, `"verification_method": "institutional_email"`.

| Error | When / what to show |
| --- | --- |
| `400` "Incorrect code. 4 attempt(s) left." | show the message as is |
| `400` "Your code has expired. Please request a new one." | show a "Send new code" button |
| `429` "Too many wrong attempts. Please request a new code." | 5th wrong code: locked for 15 minutes, the old code no longer works |
| `429` "Too many incorrect codes. Try again in Ns" | still locked |
| `422` | not 6 digits (validate in the form first) |

Wrong guesses count across resends: requesting a new code does not reset them.

### `POST /students/verify/id-card` (student)

`multipart/form-data` with one field, `file`: a JPEG, PNG or WEBP photo, at most 5 MB.
Results come back immediately (OCR takes a few seconds; show a spinner).

Verified on the spot:

```json
{ "status": "verified", "message": "ID card matched university records", "match_score": 100.0, "attempts_remaining": 4 }
```

Sent to an admin:

```json
{ "status": "under_review", "message": "Enrollment number not found in university records", "match_score": null, "attempts_remaining": 4 }
```

Rejected (can try again while `attempts_remaining > 0`):

```json
{ "status": "rejected", "message": "The card does not match your registered details", "match_score": 27.3, "attempts_remaining": 4 }
```

```json
{ "status": "rejected", "message": "University records show your course has ended", "match_score": null, "attempts_remaining": 4 }
```

Show `message` to the student. `match_score` is for information only.

| Error | When |
| --- | --- |
| `400` "The file is not a valid image" / "The uploaded file is empty" | not an image (a renamed file is detected) |
| `400` "Image resolution is too large" | huge photo: resize before upload |
| `413` "Image must be under 5 MB" | too large: compress or resize before upload |
| `415` "Upload a JPEG, PNG or WEBP image" | e.g. GIF, HEIC |
| `409` "You are already verified" | refresh status |
| `409` "Your ID card is already waiting for manual review" | show the under-review screen |
| `429` "No verification attempts left. Please contact the pantry admin." | out of attempts |

The student's last allowed attempt is never rejected automatically: it goes to an admin instead.

**Upload from the frontend.** `api.post` sends JSON, so send `FormData` through `apiRequest`,
and do not set `Content-Type` yourself (the browser adds the multipart boundary):

```ts
const form = new FormData();
form.append('file', file);   // a File from <input type="file" accept="image/jpeg,image/png,image/webp">
const result = await apiRequest<IdCardResult>('/students/verify/id-card', { method: 'POST', body: form });
```

`apiRequest` in `src/services/apiClient.ts` currently adds `Content-Type: application/json`
whenever there is a body. Skip it for `FormData`, or the upload fails with `422`:

```ts
...(options.body !== undefined && !(options.body instanceof FormData)
  ? { 'Content-Type': 'application/json' } : {}),
```

> `/students/verification/document` and `/students/admin/verification/documents` also exist.
> They are a separate supplementary document queue whose approval does **not** verify the
> student. For verification, use `/students/verify/id-card` and `/admin/verifications`.

### Notifications (any signed-in user)

- `GET /notifications` (`page`, `page_size`)
- `PATCH /notifications/{id}/read`
- `PATCH /notifications/read-all` → `{ "updated": 1 }`

```json
{
  "items": [
    {
      "notification_id": 6,
      "user_id": 11,
      "notification_type": "id_card_verification_approved",
      "title": "ID-card verification approved",
      "message": "Your student ID-card verification has been approved.",
      "related_entity_type": "verification_attempt",
      "related_entity_id": 5,
      "is_read": false,
      "created_at": "2026-12-08T19:19:04.244651+05:30",
      "read_at": null
    }
  ],
  "total": 2,
  "page": 1,
  "page_size": 20
}
```

Verification types: `email_verification_approved`, `id_card_verification_approved`,
`id_card_verification_under_review`, `id_card_verification_rejected`. When one arrives,
refresh `GET /students/status`.

---

## 4. Admin: ID card review (role `admin`)

### `GET /admin/verifications/pending`

Oldest first:

```json
[
  {
    "attempt_id": 5,
    "student_id": 8,
    "student_name": "New Student",
    "student_email": "new.student@gmail.com",
    "university": "Gautam Buddha University",
    "enrollment_number": "GBU2099999",
    "extracted_data": null,
    "match_score": null,
    "decision_reason": "Enrollment number not found in university records",
    "submitted_at": "2026-12-08T19:19:03.088681+05:30"
  }
]
```

`decision_reason` says why the automatic check couldn't decide. `extracted_data`, when present,
holds `name_on_card` and `enrollment_found` from OCR.

### `GET /admin/verifications/{attempt_id}/document`

The card image (`image/png`, `Cache-Control: no-store`). An `<img src>` can't send the
`Authorization` header, so fetch it and show a blob URL:

```ts
const res = await fetch(`${API_CONFIG.baseUrl}/admin/verifications/${id}/document`, {
  headers: { Authorization: `Bearer ${apiSession.getToken()}` },
});
const url = URL.createObjectURL(await res.blob());   // <img src={url}>; revoke it when the dialog closes
```

The image is deleted from the server once the card is approved or rejected.

### `POST /admin/verifications/{attempt_id}/approve`

No body.

```json
{ "message": "Student verification approved successfully", "attempt_id": 5, "student_id": 8, "status": "verified" }
```

### `POST /admin/verifications/{attempt_id}/reject`

Body: `{ "reason": "Photo is blurry, please upload a clearer one" }` (5–500 characters). The
student sees this reason as `rejection_reason`.

| Error | When |
| --- | --- |
| `403` "You do not have permission for this action" | not an admin |
| `404` | unknown attempt |
| `409` "This verification attempt is not awaiting review" | already decided (e.g. by another admin): reload the list |
| `422` | reason shorter than 5 characters |

---

## 5. Errors in general

- Errors have the shape `{ "detail": "message" }`; `messageFromBody` in `apiClient.ts`
  already turns that into the error text.
- `422` validation errors have a list instead: each item has `loc` (e.g. `["body", "email"]`)
  and `msg`. Use `loc[1]` to put the message next to the right form field.
- `401` on any request: the token is missing or expired (after 60 minutes). The client calls
  the unauthorized handler; send the user to sign-in.
- `403` "Student verification required (current status: pending)" from pantry or order
  endpoints: send the student to the verification screen.

## 6. Rules for the frontend

- Keep the access token in memory only (`apiSession`), never in localStorage.
- Never store or log the OTP, the password or the ID card image.
- Read the role and verification status from the server (`/auth/me`, `/students/status`),
  not from the token.
- The server enforces every rule here (verification before ordering, admin-only review,
  attempt limits); the UI checks only make the experience smoother.
