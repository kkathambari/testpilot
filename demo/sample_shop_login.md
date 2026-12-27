# Sample Shop QA — User Registration & Login (Synthetic Fixture)

## Overview
Authorized synthetic specification for demonstrating TestPilot AI Phase 1 workflows.
Do NOT use real personal data or company credentials.

## REQ-Draft: User Registration
- Users can register with an email address and password.
- Email must follow standard format and be unique (case-insensitive).
- Password must be between 8 and 64 characters and contain at least one letter and one digit.
- Upon successful registration, the user receives a confirmation banner and can sign in.

## Open Ambiguities / Questions
- Exact lockout duration after repeated failed login attempts is NOT specified in this draft.
- Maximum allowed email length is unspecified.
- Should whitespace around email addresses be trimmed automatically?

## Synthetic Login Test Placeholders
- Valid test user email placeholder: `<test_user_email>`
- Valid test password placeholder: `<test_user_password>`
