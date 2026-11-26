<!--
Copyright © Advanced Micro Devices, Inc., or its affiliates.

SPDX-License-Identifier: MIT
-->

# Bundle Rules

<!--
  RT-1 Budget-aware Bundle Optimizer -- rules file, v0.

  This is the single source of truth for the bundle solver (ps_bundle_rules.py
  parses this file; ps_bundle_data.py / ps_bundle_solver.py never hardcode any
  domain fact). Editing this file changes solver behavior with no code change
  and no redeploy of anything except this file.

  Format: standard Markdown tables under "##"/"###" headings. Section names
  and column names below are load-bearing -- ps_bundle_rules.py matches on
  them. Renaming a heading or column requires updating the parser.
-->

catalog: spring_summer.csv

## Quality threshold

A found bundle is only offered if it's an actually coherent look, not just
something that happens to fit the budget. `min_coherence_score` gates on
STYLE FIT alone -- the sum of pairwise style-compatibility terms (S-EDGE,
S-MOOD-MATCH/CLASH, S-FORMALITY, S-COLOR/S-COLOR-ECHO) plus each item's
profile-specific mood fit -- deliberately excluding price, so an expensive
item can't buy its way past a real style clash and a cheap item isn't
penalised just for being cheap. The solver rejects any candidate whose
coherence falls below this floor -- e.g. a budget so tight that only one
affordable core exists, and that core's mood badly clashes with the occasion
(see the Step 9 "boho dress in an office look" bug writeup), now falls back
to "can't put together a good look in this budget" instead of confidently
returning a bad match.

min_coherence_score: 0.0

<!-- 0.0 means: reject only when there's a net NEGATIVE style signal (an
actual clash) -- a bundle with no strong positive OR negative signal (e.g.
neutral colors, unlisted moods) still passes. Tune against real solve() logs
(compare coherence for bundles a human would call "a good match" vs
"technically affordable but wrong") once there's enough real traffic to
look at; raising it rejects more borderline bundles, lowering it lets more
through. -->

## Slots

Role an item plays in an outfit. Catalog category maps to exactly one slot.
`one_piece` (dress/jumpsuit) covers both `top` and `bottom` at once.

| slot      | categories                                              |
|-----------|---------------------------------------------------------|
| top       | Shirts & Blouses, T-Shirts & Tanks                      |
| layer     | Knitwear                                                |
| one_piece | Dresses, Jumpsuits                                      |
| bottom    | Shorts, Jeans, Trousers, Skirts                         |
| outer     | Outerwear                                               |
| footwear  | Sneakers, Sandals, Espadrilles & Flats, Loafers & Mules |
| bag       | Bags                                                    |
| headwear  | Hats                                                    |
| eyewear   | Sunglasses                                              |
| jewellery | Jewellery                                               |
| accessory | Belts & Scarves                                         |
| swim      | Swimwear                                                |

## Slot overrides

A keyword found in an item's title overrides its category-based slot (e.g. a
"cardigan" in Knitwear is a `layer`, but a "knit polo" in Knitwear is a `top`).

| keyword  | slot   |
|----------|--------|
| cardigan | layer  |
| vest     | layer  |
| polo     | top    |
| crochet  | top    |
| tee      | top    |

## Formality base

Base formality score per category, 1 (beach) to 5 (formal evening / strict office).

| category            | value   |
|---------------------|---------|
| T-Shirts & Tanks    | 2       |
| Shirts & Blouses    | 3       |
| Knitwear            | 3       |
| Dresses             | 3       |
| Jumpsuits           | 3       |
| Shorts              | 2       |
| Jeans               | 2       |
| Trousers            | 4       |
| Skirts              | 3       |
| Outerwear           | 3       |
| Sneakers            | 2       |
| Sandals             | 2       |
| Espadrilles & Flats | 3       |
| Loafers & Mules     | 4       |
| Bags                | 3       |
| Hats                | 2       |
| Sunglasses          | 2       |
| Jewellery           | 3       |
| Belts & Scarves     | 3       |
| Swimwear            | 1       |

## Formality adjust

A keyword found in an item's title or description shifts its formality score
by `delta` (added to the base above, then clamped to the 1-5 range).

| keyword            | delta  |
|--------------------|--------|
| tailored           | +1     |
| blazer             | +1     |
| cigarette          | +1     |
| trench             | +1     |
| satin              | +1     |
| crepe              | +1     |
| linen-blend blazer | +1     |
| heeled             | +1     |
| slingback          | +1     |
| penny loafer       | +1     |
| evening            | +1     |
| sequin             | +2     |
| cargo              | -1     |
| cut-off            | -1     |
| tie-dye            | -1     |
| beach              | -1     |
| terry              | -1     |
| running            | -1     |

## Color families

Catalog colors grouped into families. Neutral pairs with anything. Colors not
listed here fall back to `neutral`.

| family   | colors                                                                                                     |
|----------|------------------------------------------------------------------------------------------------------------|
| neutral  | white, off-white, ivory, ecru, beige, sand, tan, khaki, natural straw, black, navy, chocolate, olive, sage |
| blue     | sky blue, cobalt, indigo, light indigo, turquoise                                                          |
| warm     | lemon, coral, terracotta, cherry red, gold                                                                 |
| pastel   | blush, pastel pink, lilac, mint                                                                            |
| green    | emerald                                                                                                    |
| multi    | multi, tortoiseshell                                                                                       |

## Pattern load

How loud a print is: 0 = solid, 1 = quiet print (default for anything printed
that isn't listed below), 2 = loud (competes with other loud prints).

default_printed: 1

| loud print          |
|---------------------|
| large-scale floral  |
| tropical floral     |
| tropical leaf       |
| palm leaf print     |
| tie-dye             |
| awning stripe       |
| candy stripe        |
| colour-block panels |
| patchwork panels    |
| painterly floral    |
| watercolour floral  |
| botanical print     |
| gingham check       |

## Hard rules

Enforced structurally by the solver (core-slot cardinality by construction),
not parsed from this file -- listed here for documentation only.

- Exactly one pair of footwear per outfit.
- Either a bottom or a one-piece (dress/jumpsuit), never both, never neither
  (when the profile requires a bottom).
- At most one item in each accessory slot: bag, headwear, eyewear, jewellery,
  accessory (belt/scarf), layer, outer.
- Total price must not exceed the budget.
- Swimwear is only allowed in profiles that explicitly permit it.

## Soft rules

Weighted bonuses/penalties that feed the solver's score. `scope: pair` applies
per item pair; `scope: set` applies once to the whole outfit.

| id           | scope  | weight         | explain                      |
|--------------|--------|----------------|------------------------------|
| S-EDGE       | pair   | +2.0           | Catalog styles them together |
| S-MOOD-MATCH | pair   | +0.8           | Shared mood                  |
| S-MOOD-CLASH | pair   | -1.5           | Clashing moods               |
| S-FORMALITY  | pair   | -2.0 per step  | Different dress codes        |
| S-PRINT      | set    | -2.5 per extra | Loud prints compete          |
| S-COLOR      | pair   | -1.0           | Clashing color families      |
| S-COLOR-ECHO | pair   | +0.5           | Color family echo            |

### Mood clash pairs

Sporty x Romantic, Sporty x City-smart, Boho x City-smart

### Color clash pairs

warm x pastel, warm x green

## Profiles

Occasion presets: which slots are required/optional/forbidden, and the
allowed formality range.

| key            | label          | require        | optional                                                        | forbid                  | formality_min   | formality_max  |
|----------------|----------------|----------------|-----------------------------------------------------------------|-------------------------|-----------------|----------------|
| beach_day      | Beach day      | swim, footwear | top, bottom, one_piece, bag, headwear, eyewear, accessory       | outer, layer, jewellery | 1               | 3              |
| weekend_casual | Weekend casual | footwear       | top, layer, bag, headwear, eyewear, jewellery, accessory, outer | swim                    | 1               | 4              |
| city_office    | City office    | footwear       | top, layer, outer, bag, jewellery, accessory                    | swim, headwear          | 3               | 5              |
| garden_party   | Garden party   | footwear       | top, layer, bag, headwear, eyewear, jewellery, accessory        | swim                    | 3               | 5              |

### Mood bonus -- beach_day

Coastal: 1.0, Boho: 0.4, City-smart: -1.0

### Mood bonus -- weekend_casual

Essential: 0.8, Coastal: 0.5, Sporty: 0.5

### Mood bonus -- city_office

City-smart: 1.2, Essential: 0.4, Boho: -0.8, Romantic: -0.4

### Mood bonus -- garden_party

Romantic: 1.2, Boho: 0.6, City-smart: -0.3, Sporty: -1.0

## Objectives

Additional scoring presets are defined for future use. The current bundle flow
always uses `balanced`; `value` and `statement` are reserved for future
requests such as "cheaper" or "more premium".

`u_item = base + price_pull * ln(price) + accents; score = sum(u) + sum(soft) - price_penalty`

| key       | label     | price_pull   | price_penalty_per_100  | accessory_bonus  | loud_print_bonus   |
|-----------|-----------|--------------|------------------------|------------------|--------------------|
| value     | Value     | 0.0          | 0.9                    | 0.4              | 0                  |
| balanced  | Balanced  | 0.45         | 0                      | 0.7              | 0                  |
| statement | Statement | 0.9          | 0                      | 0.9              | 0.8                |
