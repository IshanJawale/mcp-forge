## imports_extra
Pick the extra import lines the code above needs, from the list in the required format.
Pick none if the code only uses json, time, uuid, os or httpx (already imported).

## helpers
Small pure functions the other slots need: input checks, date or money conversion. No API calls.
Write `pass` if you need none. At most 20 lines.

## auth_logic
Write two complete functions, using only the auth endpoints in NOTES:
- get_token(): return the current access token; the first time, log in with API_KEY and store the tokens.
- renew_token(): the token expired: get a new one (refresh, or log in again), store it and return it.
Store the tokens in a module-level dict, _auth = {"access": None, "refresh": None}. At most 30 lines.

## request_logic
Write complete functions that use get_token() and renew_token():
- api_get(path, params): one GET with headers={"Authorization": "Bearer " + get_token()}. On a 401 that
  says the token expired, call renew_token() and send it again. On 429, time.sleep() the wait time
  and send it again. Then r.raise_for_status() and return r.json().
- get_all(path, params): every item from every page, as one list, following the pagination in NOTES.
- api_write(method, path, body): only if SPEC endpoints_used has a POST or PATCH; same retries as api_get.
At most 45 lines.

## tool_body
The body of `def {tool_name}({signature}) -> dict:`. Do NOT write the def line, do NOT indent.
Check the inputs (raise ToolError("invalid_input", "...") for bad ones). Optional parameters may be None:
then do not filter on them. get_all(path, params) returns a LIST of items (all pages already read);
api_get(path, params) returns one response dict. Do not page again here.
End with `return {...}` matching the SPEC output_schema. At most 30 lines.
