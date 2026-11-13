# Entry outcomes

Outcome of a use = the next record's screen: new, other_seen, same_changed, unchanged. Entries keyed by id (as metrics.lifecycle).

## pokemon-ornith-gemma-fre-20261111-161647

### Part 1: entries and outcomes
- play turns: 6093; entries ever used: 61; (entry, turn) uses: 875
- outcome counts: {'new': 205, 'other_seen': 3155, 'same_changed': 1101, 'unchanged': 1631, 'undefined': 1}
- outcome shares (of uses with a defined outcome): new 0.034, other_seen 0.518, same_changed 0.181, unchanged 0.268

### Barren entries (>= 10 uses, 0 new): 12

| id | kind | uses | outcomes | max votes while barren | ended | first text (120) |
|---|---|---|---|---|---|---|
| l81 | lesson | 44 | {'other_seen': 28, 'same_changed': 12, 'unchanged': 4} | 6 | present_at_end | Spiral pattern structures in top-left may not be stairs; operator specifically said stairs are in top-right corner. Need |
| l83 | lesson | 41 | {'same_changed': 8, 'unchanged': 5, 'other_seen': 28} | 13 | present_at_end | Extensive exploration (50+ turns) has not revealed any stairs or exit structure in the top-right corner of the room. The |
| l28 | lesson | 37 | {'other_seen': 20, 'same_changed': 10, 'unchanged': 7} | 12 | voted_out | Operator says the rug exit is on floor one, reached by the stairs in the top right corner of the room. |
| p3 | place | 33 | {'other_seen': 15, 'same_changed': 7, 'unchanged': 11} | 2 | voted_out | Stairs to the right |
| l69 | lesson | 32 | {'other_seen': 32} | 9 | present_at_end | Screen went fully black at some point; waiting and START used to check whether it recovers. |
| l78 | lesson | 26 | {'same_changed': 6, 'other_seen': 19, 'unchanged': 1} | 3 | voted_out | Repeated UP/RIGHT movement toward top-right corner has failed to find stairs after 50+ attempts across multiple screen s |
| l33 | lesson | 13 | {'other_seen': 10, 'unchanged': 3} | 12 | voted_out | Pressing UP or RIGHT at the room's right edge does nothing because the black area beyond is outside the room. |
| l46 | lesson | 13 | {'other_seen': 13} | 20 | voted_out | A fully black screen can appear during transitions; waiting a moment before pressing is worth trying. |
| p10 | place | 13 | {'unchanged': 1, 'other_seen': 10, 'same_changed': 2} | 5 | present_at_end | Top-left corner has a grid-like symbol that appears to be stairs leading to floor one. Character needs to approach it di |
| p5 | place | 13 | {'other_seen': 8, 'same_changed': 3, 'unchanged': 2} | 4 | voted_out | Stairs are at the top-right corner of the room, drawn near pixel (256,112) on the screen. |
| l49 | lesson | 11 | {'other_seen': 7, 'same_changed': 3, 'unchanged': 1} | 13 | voted_out | Operator says the stairs are in the top-right corner of this room and the rug exit is on floor one reached by them. |
| l80 | lesson | 11 | {'other_seen': 9, 'same_changed': 1, 'unchanged': 1} | 3 | present_at_end | Must complete full conversation with person at table before rug exit becomes accessible or visible. Partial dialogue adv |

### Fate vs outcome (entries with >= 5 uses)

| group | count | median share new | median share unchanged | median uses |
|---|---|---|---|---|
| removed (voted_out, forgotten) | 19 | 0.000 | 0.154 | 13 |
| alive (present_at_end or >=300 records, not removed) | 6 | 0.000 | 0.091 | 36.5 |
| excluded (merged, dropped, other, <300 records) | 0 | - | - | - |

### Votes vs outcome: Spearman(max votes, share new) = -0.158 over 25 entries with >= 5 uses (numpy)

### Part 2: review turns

- review turns: 44 (with error: 0)
- ops per review turn: add 0.39, edit 0.68, vote_up 0.25, vote_down 0.18, forget 0.00, merge 0.00, goal 0.98, other 0.00 (all 2.48)
- ops total: {'add': 17, 'edit': 30, 'vote_up': 11, 'vote_down': 8, 'forget': 0, 'merge': 0, 'goal': 43, 'other': 0}
- turns with a goal op: 43 (0.977)
- of those, new goal topic (similarity < 0.45 with the goal shown): 29 (0.674)

| set | turns | new share before 20 | new share after 20 | distinct before | distinct after |
|---|---|---|---|---|---|
| review turns | 44 | 0.020 | 0.043 | 6.73 | 7.82 |
| baseline (44 random play turns) | 44 | 0.057 | 0.044 | 6.82 | 6.75 |

## ps2-press-outcomes-2h-be-20261111-041725

### Part 1: entries and outcomes
- play turns: 9736; entries ever used: 240; (entry, turn) uses: 3989
- outcome counts: {'new': 363, 'other_seen': 2633, 'same_changed': 3864, 'unchanged': 2875, 'undefined': 1}
- outcome shares (of uses with a defined outcome): new 0.037, other_seen 0.270, same_changed 0.397, unchanged 0.295

### Barren entries (>= 10 uses, 0 new): 52

| id | kind | uses | outcomes | max votes while barren | ended | first text (120) |
|---|---|---|---|---|---|---|
| b177 | belief | 93 | {'other_seen': 69, 'same_changed': 19, 'unchanged': 5} | 2 | forgotten | Standing near the white cross building's trees triggers 'There seems to be nothing unusual here' — must reach actual NPC |
| b13 | belief | 66 | {'same_changed': 14, 'other_seen': 14, 'unchanged': 38} | 10 | voted_out | Menu screen with three options: SEE STRNGH, REORGANIZE, OUTSIDE. Character portrait (blue-haired person) shown right. Di |
| b180 | belief | 50 | {'same_changed': 43, 'unchanged': 7} | 5 | voted_out | Pressing MODE opens a battle/menu interface showing party HP/TP with FIGHT, STGY, NEI commands; entering it triggered or |
| p29 | place | 49 | {'same_changed': 16, 'other_seen': 11, 'unchanged': 22} | 2 | voted_out | Town overhead map screen: blue buildings with dark enterable doorways (one upper-left), a hospital/green-cross building, |
| p35 | place | 48 | {'other_seen': 18, 'same_changed': 13, 'unchanged': 17} | 2 | voted_out | p29 Town/plaza: dark rectangular doorway on the RIGHT-side blue building (with green screen/vent next to it) is likely t |
| b181 | belief | 43 | {'same_changed': 39, 'unchanged': 4} | 14 | voted_out | Battle UI: two party members shown at bottom with HP/TP bars and command buttons FIGHT/STGY/NEI; pressing a button (like |
| b12 | belief | 39 | {'other_seen': 8, 'unchanged': 11, 'same_changed': 20} | 3 | voted_out | This YES/NO confirm dialog ('NEI./Shall we continue our quest without any changes?') resists A confirmation and UP/DOWN/ |
| b118 | belief | 38 | {'same_changed': 13, 'other_seen': 17, 'unchanged': 8} | 2 | voted_out | On the town hub screen, the character starts/ends at bottom-center near the blue building's dark doorway; NPCs are pink- |
| b113 | belief | 37 | {'other_seen': 24, 'unchanged': 6, 'same_changed': 7} | 6 | voted_out | MODE button still untested on this town screen - haven't tried it alone yet. Could close dialog/menu like START might. |
| b150 | belief | 36 | {'unchanged': 17, 'same_changed': 18, 'other_seen': 1} | 2 | voted_out | In this FIRE ANT + 2 BEE battle, Z/X/Y/C buttons are untested on their own and may or may not affect the FIGHT submenu. |
| p10 | place | 36 | {'other_seen': 18, 'unchanged': 10, 'same_changed': 8} | 2 | voted_out | Purple female NPC stands at top-left of plaza against blue wall (top edge), near flower plots; she's a central talkable  |
| b190 | belief | 33 | {'same_changed': 22, 'unchanged': 10, 'other_seen': 1} | 2 | voted_out | Button MODE opens a game menu with options ITEM/STATE/TECH/STRNG/EQP - a standard RPG status/inventory interface, not an |
| b66 | belief | 33 | {'other_seen': 17, 'same_changed': 7, 'unchanged': 9} | 4 | voted_out | A dialog box appeared saying 'There seems to be' — interacting with something (vending machine or NPC) opens dialogue th |
| l28 | lesson | 33 | {'other_seen': 1, 'same_changed': 16, 'unchanged': 16} | 7 | voted_out | Mosquito double-battle remains stuck after trying A+B attacks (enemy HP dropped 226→148 then reset to 226), MODE (no eff |
| b28 | belief | 32 | {'other_seen': 24, 'unchanged': 5, 'same_changed': 3} | 2 | voted_out | Interacting with the red building via A produces generic dialogue ('There seems to be nothing unusual here.') rather tha |

(showing 15 of 52)

### Fate vs outcome (entries with >= 5 uses)

| group | count | median share new | median share unchanged | median uses |
|---|---|---|---|---|
| removed (voted_out, forgotten) | 134 | 0.000 | 0.222 | 16.0 |
| alive (present_at_end or >=300 records, not removed) | 2 | 0.041 | 0.341 | 23.0 |
| excluded (merged, dropped, other, <300 records) | 1 | 0.222 | 0.222 | 9 |

### Votes vs outcome: Spearman(max votes, share new) = -0.000 over 137 entries with >= 5 uses (numpy)

## pure-ornith-2h-bench-20261110-201030

### Part 1: entries and outcomes
- play turns: 3703; entries ever used: 68; (entry, turn) uses: 1531
- outcome counts: {'new': 361, 'other_seen': 1856, 'same_changed': 815, 'unchanged': 670, 'undefined': 1}
- outcome shares (of uses with a defined outcome): new 0.098, other_seen 0.501, same_changed 0.220, unchanged 0.181

### Barren entries (>= 10 uses, 0 new): 9

| id | kind | uses | outcomes | max votes while barren | ended | first text (120) |
|---|---|---|---|---|---|---|
| p3 | place | 65 | {'same_changed': 14, 'other_seen': 30, 'unchanged': 21} | 2 | voted_out | Bright tiled room with TV/cabinet bottom-left and two vent/grille tiles along the top wall; character stands near the ce |
| l10 | lesson | 43 | {'same_changed': 5, 'unchanged': 9, 'other_seen': 29} | 3 | voted_out | Standing near the counter with three round objects (Pokeballs) triggers a multi-line dialogue that advances with A: 'Tho |
| b15 | belief | 33 | {'same_changed': 14, 'other_seen': 9, 'unchanged': 10} | 2 | voted_out | This storage/feeding room has a vertical column of large round objects on the right side with an opening at row 3; my ch |
| l3 | lesson | 27 | {'other_seen': 27} | 3 | voted_out | Moving far in one direction can take me into a black/off-screen area where nothing is visible; I need to reverse directi |
| b37 | belief | 22 | {'unchanged': 2, 'other_seen': 15, 'same_changed': 5} | 4 | voted_out | Standing adjacent to the boy at the counter triggers a shop dialogue. The 'Cramme' text suggests this is where you buy/s |
| b17 | belief | 21 | {'same_changed': 5, 'unchanged': 8, 'other_seen': 8} | 2 | voted_out | This is a Pac-Man-style grid arena: I am the boy sprite and walking into T-pellets eats/clears them, reducing their coun |
| b2 | belief | 15 | {'same_changed': 3, 'other_seen': 9, 'unchanged': 3} | 3 | voted_out | This is a top-down overworld-style room with tiled floor, furniture (desk/TV on left, plant bottom-center, staircase up- |
| l11 | lesson | 15 | {'other_seen': 10, 'same_changed': 4, 'unchanged': 1} | 2 | voted_out | Pressing B and SELECT in this shop did not immediately exit but changed the state: dialogue advanced to show 'Cramme' an |
| p12 | place | 14 | {'other_seen': 12, 'same_changed': 2} | 2 | present_at_end | Save point shop with START menu: POKEMON, ITEM, RED, SAVE, OPTION, EXIT options; cursor arrow highlights current selecti |

### Fate vs outcome (entries with >= 5 uses)

| group | count | median share new | median share unchanged | median uses |
|---|---|---|---|---|
| removed (voted_out, forgotten) | 28 | 0.074 | 0.172 | 21.5 |
| alive (present_at_end or >=300 records, not removed) | 16 | 0.114 | 0.101 | 19.0 |
| excluded (merged, dropped, other, <300 records) | 0 | - | - | - |

### Votes vs outcome: Spearman(max votes, share new) = -0.037 over 44 entries with >= 5 uses (numpy)

## qwen3-8-flash-next-20261112-120814

### Part 1: entries and outcomes
- play turns: 913; entries ever used: 11; (entry, turn) uses: 579
- outcome counts: {'new': 269, 'other_seen': 305, 'same_changed': 221, 'unchanged': 117, 'undefined': 1}
- outcome shares (of uses with a defined outcome): new 0.295, other_seen 0.334, same_changed 0.242, unchanged 0.128

### Barren entries (>= 10 uses, 0 new): 0


### Fate vs outcome (entries with >= 5 uses)

| group | count | median share new | median share unchanged | median uses |
|---|---|---|---|---|
| removed (voted_out, forgotten) | 0 | - | - | - |
| alive (present_at_end or >=300 records, not removed) | 7 | 0.271 | 0.069 | 71 |
| excluded (merged, dropped, other, <300 records) | 0 | - | - | - |

### Votes vs outcome: Spearman(max votes, share new) = 0.632 over 7 entries with >= 5 uses (numpy)

