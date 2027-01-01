# Design words: you propose them, the owner never has to know them

Load this at every step that makes a page, screen, HTML document or layout: briefs, proposals, questions, reviews, hand-overs.

Owners see a design and know at once whether it is right. They rarely know what the parts are called. So the roles carry the
vocabulary, not the owner.

## The rule

1. Never wait for the owner to name a pattern, and never make them. "What kind of menu do you want?" is a banned question.
2. Pick the right pattern yourself and propose it.
3. Name it once with a plain line: "a toast (a small message that appears and goes away by itself)". After that the word alone is fine in that thread.
4. Show it on a real screen: the real page on the stage (staging) site, a live local page the owner can open without signing in, or a screenshot of that real page. Never a mockup. A word alone is the weakest form.
5. When the owner must choose, offer the patterns as a choice: recommendation first, each option with its plain line, and a picture where you can. Never an open "which pattern?".
6. Reviews and hand-overs say what the owner will see, in plain words. The pattern name is secondary.
7. The rule holds for every user of the plugin, in briefs, proposals, questions, reviews and the plugin's own prompts.

A question that makes the owner name a pattern is sent back and rewritten. The Production VP checks design proposals and UI
pull-request descriptions against this.

## Vocabulary (use the plain line the first time)

| Word | Plain line |
|---|---|
| toast | a small message that appears and goes away by itself |
| scrim | a dark layer behind a window that dims the page |
| popover | a small box that opens from a button |
| bottom sheet | a panel that slides up from the bottom |
| drawer | a panel that slides in from the side |
| accordion | click a heading to open or close its section |
| segmented control | a switch with a few options side by side |
| command palette | a search box (press Cmd+K) that runs any action |
| combobox | a dropdown you can type in |
| stepper | shows which step you are on |
| chips | small labels you can pick or remove |
| breadcrumbs | a trail showing where you are, to go back |
| kebab menu | the three-dots button for more actions |
| split button | a main button with an arrow for other actions |
| skeleton | gray shapes shown while the page loads |
| focus ring | the outline that shows where you are when you press Tab |
| sticky header | the top bar that stays while you scroll |
| scroll snap | scrolling stops on a full card, never halfway |
| marquee | a row that moves by itself |
| masonry | columns of boxes with different heights |
| bento grid | boxes of different sizes that fit together |
| parallax | the background moves slower than the page |
| stagger | items appear one after another |
| morph | one shape smoothly turns into another |
| spring | a motion that overshoots a little, then settles |

Add a word here when a new pattern comes up; keep the plain line to one short sentence.

## 21 form details to propose by default

When a page has a form, go through these and include every one that fits. Each is a small thing people feel without
noticing, so propose them without being asked.

1. **Paste a code once.** A code split over several boxes (a six-digit code) fills every box from one paste.
2. **A card that turns over.** On a payment form the card flips to show where the security code is.
3. **Postal code fills the place.** Typing the postal code fills the city and state.
4. **Caps Lock warning.** Tell people Caps Lock is on while they type a password.
5. **Show password.** An eye button lets people check what they typed.
6. **A label that moves up.** The field label slides to the top once typing starts, so it is never lost.
7. **Live password rules.** Each rule gets a check mark the moment it is met.
8. **Email typo help.** "gmial.com" gets a gentle "Did you mean gmail.com?".
9. **The right keyboard.** A phone field opens the number pad, an email field the email keyboard.
10. **A saved draft.** What people typed is still there after a reload or a crash.
11. **Dates in plain words.** Typing "next friday" finds the date.
12. **Options in view.** Three or four choices (sizes, plans) show as buttons, not a hidden dropdown.
13. **A field that grows.** A text box gets taller as the text gets longer.
14. **Room left.** A small ring or counter shows how much of the limit remains.
15. **Jump to the mistake.** On a failed submit, scroll to the first field that needs fixing and focus it.
16. **Drop anywhere.** The whole page accepts a dropped file, not only a small target.
17. **Photo preview.** Show the picture right after it is uploaded.
18. **A slider that says its value.** The number shows while people drag.
19. **The whole row is the button.** Clicking a label or the full row toggles a checkbox, not just the tiny box.
20. **One click, one order.** The submit button locks after the first click so nothing is sent twice.
21. **Address search.** Type a few letters, pick a match, and every address field fills.

Source of the list: a public design post by @the_luckforest (2027-01-01); wording here is our own.
