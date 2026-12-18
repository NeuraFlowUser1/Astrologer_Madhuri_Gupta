# The neutral proof website (test-only)

A small website, made only for the package's own Chrome checks, so that the page tests drive a real built website
without any client's website. It is never installed on a real website and never published. Names, fees, numbers and
addresses in it are invented.

## What it is

- `site/`: the website's source, React through `React.createElement` (no JSX), built by Vite. Its pages: the home page,
  the contact page and (in one setting) a second question page; the booking pages `/booking` (the booking form over the
  version 1/2-shaped interface), `/booking/receipt` (the booking this browser keeps, else the lookup by name and phone
  number), `/booking/details` (the lookup by name and phone number), `/booking/choose` (the website's own panel over the
  format 3 modules: the route the visitor chooses, the phone code, Hinglish) and `/booking/mine` ("My booking" by a
  one-time code and by the private link). Each booking page is its own lazy chunk; general code never imports one.
- `site/src/words.json`: the website's own words. The page tests read them from here; the package's own words come from
  the package (`browser/booking/messages.mjs`, the receipt and lookup modules).
- `settings/one-provider.json` and `settings/several-providers.json`: each holds the website's format 3 settings
  (`business`, checked by the installer) and the website's own settings (`site`: its name and its question forms).
  - `one-provider`: one provider offering both routes (online by default, or at the visit), two services, English,
    Hindi and Hinglish, the email and SMS codes on, "My booking" by code, the birth details; three question pages, a
    blank question allowed, the mobile number required, the code in six boxes.
  - `several-providers`: two providers, each paid at the visit in person, English only; one question page, a question
    required, the mobile number optional, an optional booking number, one code field.
- `build.mjs`: builds one website into an empty scratch folder.

## Building it

From the package's folder (the release folder), with the pinned browser packages laid out outside the package:

```
BOOKING_PYTHON=<the checks' Python 3.12> BOOKING_BROWSER_NODE_MODULES=<…/node_modules> \
  node tests/fixtures/proof-website/build.mjs --out <empty scratch folder> --layout single-form|stepped \
  --setting one-provider|several-providers
```

It copies the package, seals the copy as a test copy, installs it into a throwaway project (a fresh Git folder) with the
package's own installer, builds the website with `tools/build/surfaces.mjs` (every built file classified booking or
general) and `tools/build/page-modes.mjs` (the ON and OFF pages), and prints the three settings the page tests read:
`BOOKING_WEBSITE_PROOF_PROJECT`, `BOOKING_WEBSITE_PROOF_SITE` and `BOOKING_PROOF_LAYOUT` (`single-form` or `stepped`;
the layout is never read from a folder name). Nothing is written into the package; no `node_modules` or build output is
kept here.

## The pinned browser packages

`playwright-core` 1.65.2, `vite` 8.4.1, `react` and `react-dom` 19.3.1, `react-aria-components` 1.21.1,
`@internationalized/date` 3.12.4, `pdf-lib` 1.17.1 and `@pdf-lib/fontkit` 1.1.1, exact versions, installed with
`npm ci` from their own lock, outside the package. Chrome is named by `BOOKING_CHROME_EXECUTABLE`.
