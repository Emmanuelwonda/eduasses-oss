# AI provider setup

EduAssess works without any AI provider: the deterministic mock
provider is used for demos/tests and is always labelled `mock`. A real
provider is opt-in, configured **only through environment variables**.
Never put an API key in code, settings files committed to git, the
database, or chat.

## Environment variables

```bash
export EDUASSESS_AI_API_KEY="..."        # required for a real provider
export EDUASSESS_AI_MODEL="..."          # required: model name
export EDUASSESS_AI_BASE_URL="https://api.openai.com/v1"  # optional
export EDUASSESS_AI_TIMEOUT="30"         # optional, seconds
export EDUASSESS_AI_MAX_RETRIES="2"      # optional, extra attempts
```

Any OpenAI-compatible chat-completions endpoint can be used via
`EDUASSESS_AI_BASE_URL`. With no key (or no model) the state is
honestly `not_configured` and no fake comment is substituted.

## Failure behaviour (structured error codes)

Provider failures raise structured errors with a stable `code`, shown
in the Django UI and returned as HTTP 503 JSON by
`POST api/students/<pk>/generate-comment/`:

| Code | Meaning | Retried? |
| --- | --- | --- |
| `not_configured` | Key/model missing or invalid timeout/retry config | No |
| `auth` | Provider rejected credentials (HTTP 401/403) | No |
| `rate_limit` | HTTP 429 | Yes, bounded backoff |
| `timeout` | Request exceeded the timeout | Yes, bounded backoff |
| `invalid_response` | Malformed/empty response, other HTTP errors, or output failing validation | 5xx only |
| `monthly_cap_exceeded` | School monthly cap reached; no call was made | No |

Retries are bounded (`EDUASSESS_AI_MAX_RETRIES`, default 2 extra
attempts) with exponential backoff. Error messages never include the
provider response body or the API key.

## Prompt version, style, language

- Every suggestion records `PROMPT_VERSION`
  (`eduassess-report-comment/v2` in v0.5) in the audit trail and, in
  Django, on the `CommentApproval` row (visible in admin).
- Comment style: `concise`, `detailed`, or `encouraging` (default).
  Django: `EDUASSESS_AI_STYLE` setting, overridable per request.
- Language: BCP-47 code, default `en`. Django:
  `EDUASSESS_AI_LANGUAGE`. **Honest limit:** only English has been
  exercised by this project's tests/evaluation. Other codes are passed
  to the provider as a scaffold; output quality is untested and the
  teacher-approval gate still applies. No translations are bundled or
  faked.

## Usage, cost, and the monthly cap

- Token/cost accounting records **only what the provider reported**
  (`usage.prompt_tokens` etc., and a cost figure only if the provider
  itself returns one). Absent fields stay `None` = unknown. EduAssess
  never estimates tokens or cost from price lists.
- Django `GET api/ai-usage/` reports this month's real-provider call
  count, the configured cap, remaining calls, and summed reported
  tokens/cost (`null` when nothing was reported).
- Set a per-school monthly cap with the Django setting
  `EDUASSESS_AI_MONTHLY_CALL_CAP` (e.g. `500`). Once reached,
  generation refuses with `monthly_cap_exceeded` **before** any
  provider call. Mock suggestions never count against the cap.
- Core-only hosts can use `eduassess.ai.MonthlyCallCap` /
  `check_monthly_cap` with their own persisted count.

## Privacy checklist before enabling a real provider

1. Confirm your provider's data-retention/training terms are
   acceptable for your school and jurisdiction.
2. Remember what leaves the building: subject names, totals, grades,
   average, position, style/language, and the instruction text. No
   student name, ID, or class is ever in the payload (test-enforced).
   Subject names are school-entered data — keep them free of student
   personal data.
3. Keep the key in the environment/secret manager only; rotate it if
   it ever appears in a log, screenshot, or commit.
4. Set a monthly cap and check `api/ai-usage/` after the first week.
5. Keep teacher approval on: suggestions are `pending` until a
   teacher approves/edits; consider
   `EDUASSESS_SEPARATION_OF_DUTIES` / approver-group settings.
6. Run the evaluation harness and keep the report:
   `python3 -m eduassess eval --report eval-report.md`
   (mock/synthetic by default — see
   [ai-safety.md](ai-safety.md) for what it does and does not prove).
