# Accessibility

OpenFurrow's pages aim at WCAG 2.1, levels A and AA, which the Justice Department's rule under Title II of the Americans
with Disabilities Act asks of a public university's web services. This is what has been checked, how, and what has not.

## How it is checked

With every change that goes into `main`, in Chromium, Firefox and WebKit (`tests/testInBrowser.py`):

- **axe-core's rules** for WCAG 2.1 A and AA on every kind of page, those of the administration included, in English and in
  Arabic, which runs from the right.
- **Reflow** (1.4.10): at 320 pixels wide, which is 400 % zoom on an ordinary screen, no page scrolls sideways; wide tables
  scroll within themselves, by keyboard too.
- **Text spacing** (1.4.12): with wider lines, letters and words nothing is cut off.
- **The keyboard alone** (2.1.1, 2.1.2, 2.4.1, 2.4.7): a trial's page is walked from the skip link to its end, the focus is seen at every
  stop and is trapped at none, and plots are rated without a pointer.
- **Size of what is tapped:** 44 by 44 pixels on touch screens, on a phone upright and on its side, a tablet, a Surface and a
  Chromebook. WCAG 2.2 asks for 24.

## Conformance report

After the headings of the VPAT 2.5, WCAG edition. *Supports*: no fault is known and the criterion is tested. *Not yet evaluated*: no
one has checked it as a person must.

| Criteria | Level | Conformance | Remarks |
|---|---|---|---|
| 1.1.1 Non-text content | A | Supports | Charts name what they show and stand beside the table of their numbers; a plot label's code says which plot it opens. A photograph carries the caption its owner typed, which may be empty. |
| 1.2.1 to 1.2.5 Time-based media | A, AA | Not applicable | There is no audio or video. |
| 1.3.1 to 1.3.3 Structure, sequence, sensory characteristics | A | Supports | Headings, lists, tables with header cells, labelled fields. |
| 1.3.4 Orientation, 1.3.5 Input purpose | AA | Supports | Names and passwords say what they are for. |
| 1.4.1 Use of colour | A | Supports | A plot's state has a mark, a chart's line a shape and a dash of its own. |
| 1.4.2 Audio control | A | Not applicable | |
| 1.4.3 Contrast, 1.4.11 Non-text contrast | AA | Supports | Text by axe; lines of charts and borders of fields measured when the colours were chosen. |
| 1.4.4 Resize, 1.4.10 Reflow, 1.4.12 Text spacing | AA | Supports | |
| 1.4.5 Images of text | AA | Supports | There are none. |
| 1.4.13 Content on hover or focus | AA | Supports | What a chart shows on hover is in the table beside it. |
| 2.1.1 Keyboard, 2.1.2 No trap, 2.1.4 Shortcuts | A | Supports | There are no single-key shortcuts. |
| 2.2.1 Timing, 2.2.2 Pause | A | Supports | A session ends after the hours the server sets; values rated in the field are kept and sent after signing in again. |
| 2.3.1 Flashes | A | Supports | Nothing flashes. |
| 2.4.1 Skip link, 2.4.2 Titles, 2.4.3 Focus order, 2.4.4 Link purpose | A | Supports | |
| 2.4.5 Multiple ways, 2.4.6 Headings and labels, 2.4.7 Focus visible | AA | Supports | |
| 2.5.1 to 2.5.4 Pointer gestures, cancellation, label in name, motion | A | Supports | Nothing needs a gesture or a movement. |
| 3.1.1 Language of page | A | Supports | |
| 3.1.2 Language of parts | AA | Partially supports | What people typed is not marked with its language, which OpenFurrow does not know. |
| 3.2.1 On focus | A | Supports | |
| 3.2.2 On input | A | Partially supports | Choosing a language or an assessment from a list opens the page for it at once. |
| 3.2.3, 3.2.4 Consistent navigation and identification | AA | Supports | |
| 3.3.1 Errors identified, 3.3.2 Labels | A | Supports | |
| 3.3.3 Suggestions, 3.3.4 Prevention | AA | Supports | Deleting asks first; a value outside its limits asks to be confirmed; values keep their history. |
| 4.1.1 Parsing, 4.1.2 Name, role, value | A | Supports | |
| 4.1.3 Status messages | AA | Supports | What is kept and what is sent is announced on the field page. |

**Not yet evaluated:** use with a screen reader (NVDA, JAWS, VoiceOver, TalkBack) by a person who relies on one, and with speech input.

**Files it makes:** the Word report has real headings, header rows that repeat, a language, and a description on every chart. A page printed to PDF
by the browser is tagged by the browser; Chrome does.

## Something in your way?

Report it as an issue on GitHub, or to whoever runs your server. It is treated as a defect, not as a wish.
