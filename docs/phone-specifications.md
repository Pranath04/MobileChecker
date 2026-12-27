# Phone Specifications

Requirements for choosing a new phone (India). Updated on 27 December 2026.

## How to read the limits

- `>=` means that value or higher (the value itself counts)
- `>` means strictly higher (the value itself does not count)
- `<=` means that value or lower (the value itself counts)

## Must-have (reject the phone if any one fails)

| Spec | Rule | Meaning |
|---|---|---|
| Price | `<= 45000` | ₹45,000 or less |
| AnTuTu score | `> 1000000` | Above 10 lakh. **Most important spec** |
| RAM size | `>= 8 GB` | 8 GB or more |
| RAM type | LPDDR4X, LPDDR5 or LPDDR5X | Any of the three |
| Storage size | `>= 256 GB` | 256 GB or more |
| Storage type | `>= UFS 3.1` | UFS 3.1, 4.0 or 4.1 |
| Battery | `>= 6000 mAh` | 6000 mAh or more |
| Battery type | Lithium-ion or silicon-carbon | Either one |
| Charging | Fast charging | No minimum wattage set |
| Display type | AMOLED | |
| Display shape | Flat | No curved displays |
| Back camera | Sony main sensor, with OIS | Both needed |
| Android version | `>= 16` | Android 16 or newer |
| OS updates | `>= 3 years` | 3 years or more |
| IP rating, dust (first digit) | `= 6` | IP6x |
| IP rating, water (second digit) | `>= 7` | IP67, IP68 or IP69 |
| Wi-Fi | `>= Wi-Fi 6` | Wi-Fi 6, 6E or 7 |
| Bluetooth | `>= 5.2` | Bluetooth 5.2 or newer |
| Availability | In stock | Never list out-of-stock phones |

RAM, storage and price must match the **same variant**. Do not combine the price of one variant with the storage of another.

The in-stock rule applies to the buying list only. Upcoming phones go in the watch list below.

## Watch list (as of 27 December 2026)

Keep the budget at ₹45,000 and wait for prices to drop. Buy only when the price is ₹45,000 or less and every must-have rule passes.

Prices here are rounded (₹46,999 is written as ₹47,000).

| Phone (8 GB / 256 GB) | Status | Price now | Earlier price | What is stopping it |
|---|---|---|---|---|
| OnePlus Nord 6 | On sale | ₹47,000 | ₹39,000 (launch, April 2026) | Price only. Needs a drop of about ₹2,000 |
| vivo T5 Pro | On sale | ₹47,000 | ₹34,000 (May 2026) | Price only. Needs a drop of about ₹2,000. OIS confirmed |
| iQOO 16s | Launches 7 January 2027 | ₹60,000 to ₹70,000 (expected) | Not launched yet | Needs a drop of ₹15,000 or more. Check all rules after launch |

## Upcoming phones

- Keep upcoming phones in their own list, with launch date and expected price
- Mark each launch date as confirmed or expected
- On launch day, replace expected details with the real ones and check every must-have rule
- Move a phone to the buying list only when it is in stock and passes every rule

## Sale periods to check prices

| Sale | When |
|---|---|
| New Year sales | Around 1 to 6 January 2027 (reported, not announced) |
| Amazon and Flipkart Republic Day sales | Mid-January 2027 (expected, not announced) |

## Preferences (use for ranking, do not reject)

Best option first.

| Spec | Order of preference |
|---|---|
| Processor | Snapdragon or Dimensity, then Exynos |
| Battery type | Silicon-carbon, then lithium-ion |
| Water rating | IP69, then IP68, then IP67 |
| Screen glass | Toughest first: Gorilla Armor, Victus 2, Victus+ / Victus, 7i, older types |
| Body toughness | MIL-STD-810H, then 810G, then none |
| Front camera | Sony sensor preferred |
| Bluetooth | 6.0 preferred |

## Nice to have

- NFC
- Front camera autofocus

## Brands, in priority order

1. iQOO
2. Vivo
3. Google Pixel
4. Samsung (optional: good displays, but concerns about price and Exynos processors)
5. OnePlus (doubtful: green line screen problem)
6. Oppo and Realme (last choice, no order between them)

## Brands to exclude

| Brand | Reason |
|---|---|
| Redmi, Xiaomi, Poco | Not wanted |
| Apple | Price too high, and prefers Android |
| Nothing | Has heard of OS problems |
| Infinix, Tecno, Lava | Not confident in their quality |
| Honor | Not wanted |
| Motorola | Not wanted |

## What the website should do

- Run locally on the phone (Termux) and open in the phone's browser
- Find phones in stock online that pass every must-have rule
- Rank them by the preferences and the brand order, with AnTuTu as the most important spec
- Keep the watch list, and check its prices more often during sale periods
- Watch for new phone releases that match
- Show prices rounded to the nearest ₹100 (₹33,999 shows as ₹34,000), but store and compare the exact price
- Track prices, show price history and alert on price drops
- Help choose between the matching phones
- If a spec cannot be confirmed for a phone, show it as "not confirmed" instead of guessing
