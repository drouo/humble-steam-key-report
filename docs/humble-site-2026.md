# How the Humble library works since the November 2026 redesign

Checked by hand against the live site on 2026-12-25. The old JSON endpoints are gone: `/api/v1/user/order` answers 404.
The site is now a Next.js app. The library page loads its list with a "server action", a POST to the page itself.

## Finding the action id

The id changes whenever Humble deploys, so never hard-code it. It is in one of the page's `/_next/static/chunks/*.js` files:

    ...(0,r.createServerReference)("<40 to 44 hex characters>",r.callServer,void 0,r.findSourceMapURL,"filterUserLibrary")...

One file can hold several of these, for different action names.

## Request

`POST https://www.humblebundle.com/home/library`, headers `Next-Action: <id>` and `Accept: text/x-component`, form fields in
exactly this order (`0` must be last; n = page number from 1, size = page size, 200 works):

| field | value |
|---|---|
| `_1_requestId` | `1` |
| `_1_query` | empty |
| `_1_sort` | `mostRecent` |
| `_1_cursor` | size * n |
| `_1_page` | n |
| `_1_limit` | size |
| `_1_hideRevealed` | `false` |
| `_1_hideExpired` | `false` |
| `_1_dateExpires` | empty |
| `0` | `[{"results":[],"pagination":{"page":1,"totalPages":1,"totalDocs":0},"success":true},"$K1"]` |

An outdated action id gives status 409.

## Response

Text, one row per line: a row id, a colon, then JSON. The row we want is the one whose JSON is an object with a `results`
list; its row id can change. Other rows can be anything. See `tests/fixtures/library-page-1.txt` (invented data).

- `pagination`: `page`, `totalPages`, `totalDocs` (number of items, not keys). `success`: true.
- `results`: items. `itemType` is `content-entitlement` (has `entitlements.keys` and `entitlements.downloads`, either can be
  empty) or `entitlement-group` (an old Humble Choice month, no keys).
- Item `id` is the content id: its page is `/home/library/content/<id>`. `subTitle` is the bundle name.
- The text `$undefined` means "no value", the same as null. Any field can have it.

A key in `entitlements.keys`:

| field | meaning |
|---|---|
| `id` | key id, unique |
| `title` | name of the game |
| `type` | `steam`, `gog`, `epic`, `generic`, ... or null |
| `redemptionData.keyFormatted` | the key, null until it is revealed |
| `redeemedAt` | ISO time it was revealed, or null. **Can be set while `keyFormatted` is null**: revealed, value not shown |
| `giftStatus` | `unassigned` or `gifted` |
| `expired` | true or false |
| `unavailableAfter` | ISO time after which it can't be revealed, or null. Can have passed while `expired` is still false |
| `outOfStock` | true or false |

There is no Steam app id any more, on any key.
