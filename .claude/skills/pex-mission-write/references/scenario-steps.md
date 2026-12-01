# Scenario steps

A scenario is an ordered list of steps a real tester would carry out in one sitting, on an Android
device or in a browser page. One vocabulary runs on both; the target decides which. It runs after the
app is installed and started, or after the site is opened. Keep it under 40 steps, and write the
fewest that answer the question.

Every step is exactly one of these five, plus an optional `name` used only as a label.

- `goal: "…"` — one instruction the AI worker carries out on the screen. Optional `until: {text: "…"}`
  stops the goal early once that text appears. Reaching it proves navigation, nothing later. Add
  `expect: "…"` to say what the page must show once it is reached: the AI worker judges it, and a goal
  reached short of it fails and becomes a P2 finding, and the steps after it still run. When the
  evidence cannot show it either way, such as a tooltip that never opened, the step is a coverage gap,
  not a failure. A goal that does not reach its outcome stops every step after it. On a web page, a
  goal can ask the worker to make a visitor's mistake, such as a double submit or going back
  mid-load; it does so in one `burst` action. An Android goal has no `burst`.
- `check: {<one fact>, within: N}` — the fact has to become true once inside N seconds. Default 10.
- `hold: {<one fact>, for: N}` — the fact has to stay true across the whole N seconds.
- `event: {<one operation>}` — something done to the device or the page rather than to the app.
- `manual: "…"` — ask the person running the mission to do something, with an optional `timeout` in
  seconds (default 300). Add `ask: "SMS code"` when they should supply a value instead: the run page
  shows a field, and the console types the answer into the focused text field (ASCII only, one field
  per step). On Android, recording stops while they work, so use it for sign-in, payment and anything
  else the AI worker must not see or type. On the web it means "do something outside the page —
  approve the request, revoke the entitlement, send the code — then continue". A `goal` step can also
  pause and ask for one value on its own when the app demands one, so no manual step is needed just
  to hand over a code.

## The facts a check or hold may state

Exactly one per step.

| Fact | On Android | On the web |
| --- | --- | --- |
| `text: "…"` | That text is readable on the app's own screen. | That text is readable in the page. |
| `text_absent: "…"` | That text is not on the app's own screen. Anchor the screen first with a goal. | Same, in the page. |
| `text_match: '…'` | Some text on the app's own screen matches this regular expression. | Same, in the page. |
| `screen: {contains: "…"}` or `{equals: "…"}` | The focused package/activity matches. | The page address matches. |
| `playing: true` or `false` | MediaSession reports playback, corroborated by position updates. | The first `<video>`/`<audio>` element that has loaded anything reports it. |
| `notification: {text: "…", present: true}` | This package is showing a matching notification now. | The page created a matching notification through the Notification API. |
| `no_crash: true` | No fatal exception or ANR attributed to this package since the last goal or event. | No uncaught page error since the last goal or event. |
| `title: {equals, contains, max_length}` | Not available. | The document title; every part given must hold. |
| `meta: {name: "description", contains: "…"}` | Not available. | A `<meta>` by name or property; without `contains` it only has to exist. |
| `link: {rel: canonical, href_contains: "…"}` | Not available. | A `<link>` in the head by its rel. |
| `href: {text: "Buy now", contains: "/buy/"}` | Not available. | The address of the link with that visible text. Read, never opened. |
| `jsonld: {type: Book, field: author.name, equals: "…"}` | Not available. | A JSON-LD item of that `@type`, `@graph` included; `present: false` for its absence. |

`text`, `text_absent` and `text_match` may add `in:` to read one part of a web page: `in: main` (or
`header`, `footer`, `nav`, `aside`), `in: {heading: "Reviews"}` for the section under that heading, or
`in: {selector: "…"}`. Use it when the same words appear elsewhere on the page, such as a price in the
basket and in a recommendation. A landmark or selector reads every element it matches and joins their
text, so give a selector that matches only the element you mean.

Use `text_match` for text that changes by design, such as a date, a count or a relative time:
`text_match: 'Updated (\d+ days? ago|today)'`. Keep it in single quotes, because a backslash inside
double quotes starts a YAML escape. `\d` matches digits in any script. Start with `(?i)` to ignore case.
A pattern that does not compile is refused on save.

Three modifiers apply to any of them:

- `policy: unknown` when nobody has confirmed what the right behaviour is. The result is recorded as
  an observation: severity info, no score deduction, never release-blocking, and never required.
- `severity: P1 | P2 | P3 | info`, default P2, used when the fact is contradicted.
- `required: false` for a diagnostic check that should not stop the steps that follow. Confirmed facts
  are required by default; unknown-policy facts can never be required. A skipped step names the step
  that stopped it.

## The operations an event may perform

`route: direct | <saved route id>`, which changes the way out mid-run and may carry the `speed` and
`delay_ms` the route is to be measured under, `network: wifi | cellular | offline | restore`,
`speed: edge | gsm | umts | lte | full` with an optional `delay_ms`, a standalone `delay_ms`,
`wait: N`, `home: true`, `back: true`, `kill: true`, `relaunch: true`, `deep_link: "https://…"`, and
`open_notification: "…"` which opens the one notification posted with that text.

A `route` step needs a mission that runs through the local relay: connections in flight are dropped so
the next request takes the new way out, and a route that cannot be established stops the run rather
than falling back to a direct connection.

On the web: `kill` drops the document to `about:blank` (in-memory state gone, cookies and storage
kept), `home` brings another tab in front so the page goes hidden, `relaunch` brings the page back and
reloads it, `back` is the browser's own back, and `deep_link` opens a URL on a host the mission is
allowed to visit. `speed`, `delay_ms` and `network: wifi | cellular` shape the browser and need
Chromium; `offline` and `restore` work in any browser.

A website mission may also set `viewport: 360x800` (any WIDTHxHEIGHT, each side 240–3840) and
`color_scheme: light | dark | no-preference`. Android missions refuse both.

## What a scenario cannot prove

Say so in the mission rather than implying otherwise.

- Changing the transport is not changing a subscription, and not proof of zero-rating or entitlement.
- Emulator shaping, and browser throttling, are configuration evidence. Neither measures what the app
  actually transferred.
- Offline playback shows the download is usable over the seconds measured. It is not byte integrity.
- `pm clear` resets app data on the device. It is not a reinstall and it changes nothing server-side.
- On the web, `kill` drops the document but keeps cookies and storage, so it tests in-memory state,
  not a cold start from nothing; and `no_crash` means no uncaught page error, not that nothing failed.
- An operator step is an attestation that a person did something, not a verified server state.

## Placeholders

Write `<Movie title>`, `<Search term>`, `<Account identifier>` and similar wherever a real value has to
be supplied. A mission cannot be saved while any `<…>` remains, which is what stops a template running
against the wrong content. The console lists every distinct placeholder as a blank above the step list
and disables the run button until each one is filled.

## Writing a journey others can fill in

A shipped journey is a scenario someone else picks from the gallery and runs in a minute.

- Two to four blanks, no more. Phrase each as an instruction to the person filling it in —
  `<Text shown only when signed in>`, not `<text>`. Every blank should contain a space.
- Use the same blank everywhere it means the same value; filling it once fills all of them.
- Say what the journey needs in `needs`: an operator to sign in, Chromium when run on a website.
- Carry no `platform`. The target decides it, and a journey that avoids `snapshot` runs on both.
