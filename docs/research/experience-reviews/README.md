# Snowdesk information architecture review

**Can someone decide where to go tomorrow, then pick up the plan again?** Start with the [December 2026 baseline](2026-12-27.md). Judge the navigation by the journeys it supports, even if the tabs change. Review how people reach and leave existing detail panels. Their contents are outside this exercise.

## 1. Test the structure

Before adding or moving a destination, write down the question it answers. Ask someone where they would look before showing the proposed placement. Record their words and first choice. Compare the current and proposed paths.

| User intent | Starting point to test | Challenge the placement |
| --- | --- | --- |
| Understand conditions, explore terrain or find a line | Primary navigation on the map | Can a first-time visitor start by sight? What other task loses space if this gets a tab? |
| Identify a particular thing on the map | Tap the object to open its existing detail panel | Does the user have to guess which menu owns it? |
| Change what is visible for this outing | Relevant subject panel | Can the user tell what is showing after closing it? |
| Set a lasting display preference | Layers, with a shortcut from the relevant panel | Do both paths reach the same setting? |
| Return to a place, line or plan | Saved or the relevant personal destination | Can someone distinguish a bookmark, a private route and a dated trip? |

Treat this table as a hypothesis. Give every action a clear home. Keep shortcuts when they save a detour. Leave a panel short when the map already answers the question.

## 2. Run the same journeys each month

Give the prompt without naming controls. Use the same starting area, day, data and zoom for each comparison. Begin as a guest on a phone. Repeat in the installed app and mobile browser. Include returning users and signed-in paths where relevant. Alternate which version people see first.

| Mission | Prompt | Evidence of success |
| --- | --- | --- |
| Explore | “Find a tour in this unfamiliar valley. You don't know its name.” | The person discovers a line by sight and opens it without signing in. |
| Understand | “Which avalanche bulletins apply along this line tomorrow? What do these colours mean?” | They reach the relevant regions, identify the active key and return to the line. A regional rating stays associated with its region and date. |
| Understand | “Where is the nearest available forecast for this spot?” | They identify the actual weather point and distinguish it from the tapped location. |
| Explore | “Inspect the steep ground on the way up, then return to the tour.” | They find terrain controls, know what remains visible and recover their place. |
| Plan | “Keep this tour and a place for later. Come back tomorrow and find both.” | They can find Saved and reopen both after restart. Record any guest restrictions and what they expected to sync. |
| Plan | “Prepare for losing signal. Where can you check what is on this phone?” | They locate downloads and coverage. Verify offline operation separately. |

Check the cost of the new structure too. Can people still reach Today, Trips, Help and account settings? Can they start from a shared link and get back to the map?

## 3. Inspect every transition

For each destination, sketch **before → action → after → return** using the [Design System](../../design-system.md). Vary one starting condition at a time.

- Try the first tap, repeat tap, another tab, a map object, close and Back. Include an existing selection, a second visible layer and a date without data.
- Record the visible layers, open panel, selected object, date, map centre and zoom separately. Mark intentional changes. Look for a disappearing route, an unexpected camera move or a second panel competing for attention.
- Ask “What is showing now?” and “What will happen if you tap again?” Check that people can distinguish a preference being enabled, data actually appearing and a panel being open.

## 4. Record a decision

Copy the block below into a dated file alongside the baseline. Keep previous reviews intact. Use one row per journey and starting state. Pair screenshots at the same scale. Distinguish design inspection, observed walkthroughs and participant tests.

> - **Date / release / design version / reviewer**
> - **Device / browser or installed / account / map state**
> - **Evidence type / participants / limitations**
> - **Proposed change and expected improvement**

| Task and starting state | Current path | Proposed path | First choice and outcome | Lost context or trade-off | Evidence link |
| --- | --- | --- | --- | --- | --- |
| | | | | | |

Record **independent**, **assisted**, **blocked** or **untested**. For participant tests, report correct first choices and independent completions as counts out of attempts. Note wrong turns and prompts. Keep untested cases separate. A mockup can demonstrate placement but cannot establish completion.

**Keep, revise or investigate?** State what improved, what became harder and what evidence would change the decision. Treat misleading safety information or a lost plan as blockers even when the path is shorter. If the evidence is inconclusive, name the next test.

## Worked example · Avalanche, December 2026

The [mobile navigation handoff](mobile-navigation.md) supersedes the two-tap experiment. In the guest baseline, Avalanche danger is under Layers → Conditions. A named tab makes the control visible but takes space previously used by other destinations.

| Starting state | Action | Expected result |
| --- | --- | --- |
| Avalanche off or on, route selected | Tap Avalanche | The compact panel temporarily replaces route details. Visibility stays unchanged. |
| Panel open | Change Show on map | Only the Avalanche layer changes. The panel stays open. |
| Panel open | Tap Avalanche again or close | Route details return. Date, camera and chosen visibility persist. |
| Panel open | Select a region | Its existing detail panel takes focus. The route remains visible. |
| SLABS enabled in Layers | Zoom into eligible Swiss terrain and back out | The map key follows the shading. The preference stays on. |

**Investigate.** Can participants see which layers are enabled with all panels closed? Can they hide Avalanche, return to the route and find the map key? Compare the same tasks in the baseline. Participant outcomes remain untested.
