# UX spec review: checklists and sources

Every rule below has a code (W1, H3, C2, P, R ...). Put the code in the "Rule" column
of a finding. Quotes were checked against the live pages on 2026-10-14.

## Sources

| Key | Source | URL |
|---|---|---|
| CW | NN/g, "Evaluate Interface Learnability with Cognitive Walkthroughs" | https://www.nngroup.com/articles/cognitive-walkthroughs/ |
| NH | NN/g, "10 Usability Heuristics for User Interface Design" | https://www.nngroup.com/articles/ten-usability-heuristics/ |
| SEV | NN/g, "Severity Ratings for Usability Problems" | https://www.nngroup.com/articles/how-to-rate-the-severity-of-usability-problems/ |
| CB | NN/g, "The User Experience of Chatbots" | https://www.nngroup.com/articles/chatbots/ |
| EM | NN/g, "Error-Message Guidelines" | https://www.nngroup.com/articles/error-message-guidelines/ |
| TGF | Telegram, "Telegram Bot Features" | https://core.telegram.org/bots/features |
| TGA | Telegram, "Telegram Bot API" | https://core.telegram.org/bots/api |
| WCAG | W3C, "Web Content Accessibility Guidelines (WCAG) 2.2" | https://www.w3.org/TR/WCAG22/ |
| MS | Microsoft Learn, "Conversational user experience in the Bot Framework SDK" | https://learn.microsoft.com/en-us/azure/bot-service/bot-service-design-principles |

## W: cognitive walkthrough (CW)

CW calls the method "a task-based usability-inspection method" for "the
learnability of a system from the perspective of a new user". Ask the four
questions at each step of each task. A "no" or "the spec does not say" is a
finding.

| Code | Question (CW, verbatim) |
|---|---|
| W1 | "Will users try to achieve the right result?" |
| W2 | "Will users notice that the correct action is available?" |
| W3 | "Will users associate the correct action with the result they're trying to achieve?" |
| W4 | "After the action is performed, will users see that progress is made toward the goal?" |

## H: Nielsen's 10 heuristics (NH), mapped to a chat bot

| Code | Heuristic (NH name) | Check in a chat bot spec |
|---|---|---|
| H1 | Visibility of System Status | Every user action gets a visible reply. A slow step (a recognition, a report, an upload) tells the user that it is in progress. |
| H2 | Match Between the System and the Real World | Texts use the words of the user's domain. No internal names (table, status code, enum value). |
| H3 | User Control and Freedom | NH: "They need a clearly marked "emergency exit" to leave the unwanted action". Every multi-step flow has a cancel and a back. Every save has an undo or an edit. |
| H4 | Consistency and Standards | One term per concept in all texts and buttons. Same action, same button label, same place. |
| H5 | Error Prevention | Destructive actions ask for confirmation. Input formats are shown before the user types. |
| H6 | Recognition Rather than Recall | NH: "Minimize the user's memory load by making elements, actions, and options visible." Prefer buttons to commands the user must remember. |
| H7 | Flexibility and Efficiency of Use | Frequent tasks take few steps. A repeat of a recent item is one tap. |
| H8 | Aesthetic and Minimalist Design | Messages are short. No message mixes two tasks. |
| H9 | Help Users Recognize, Diagnose, and Recover from Errors | NH: "Error messages should be expressed in plain language (no error codes)". See section E. |
| H10 | Help and Documentation | /help says what the bot can do and lists the commands. |

## C: chat bot checks (CB, MS)

| Code | Check | Source quote |
|---|---|---|
| C1 | The first message and /help tell what tasks the bot can do. | CB: "Clearly tell people what tasks the bot can do. Make sure you don't create false expectations." |
| C2 | Both buttons and free text are accepted where the user gives an answer. | CB: "Both of these input mechanisms were important and they should be both present." |
| C3 | Input that the bot does not understand gets an honest "I did not understand" and a way forward. | CB: "Recognizing that a question was not understood was disappointing, but better than a blatantly wrong answer" |
| C4 | A stuck user has an exit: help, a menu, or a person. | CB: "Offer an escape hatch in the form of a real human, a phone number, or a link to a different interaction channel." MS: "Does the bot guide the user when they're stuck; either via handover to a live agent or by providing relevant help?" |
| C5 | The bot never asks again for data it already has. | CB: "Save information from one task to the next." MS: "A great conversational bot doesn't require users to type too much, talk too much, repeat themselves several times, or explain things that the bot should automatically know and remember." |
| C6 | A task takes few turns. | MS: "Does the bot easily solve the user's problem with minimal back and forth turns?" |
| C7 | The user can find each feature. | MS: "Is the bot discoverable and easy to invoke?" |

## T: Telegram checks (TGF, TGA)

| Code | Check | Source quote |
|---|---|---|
| T1 | The commands are registered, so the client shows them with descriptions. | TGF: "Suggest a list of supported commands with descriptions when the user enters a /" and "In all bot chats, a menu button appears near the message field." |
| T2 | /start, /help and, if applicable, /settings exist and do what users expect. | TGF: "/start - begins the interaction with the user, like sending an introductory message." "/help - returns a help message, like a short text about what your bot can do and a list of commands." |
| T3 | Every inline button press is answered, also when no text is sent. | TGA: "Telegram clients will display a progress bar until you call answerCallbackQuery. It is, therefore, necessary to react by calling answerCallbackQuery even if no notification to the user is needed" |
| T4 | A button that toggles a setting or opens a new page edits the message in place. | TGF: "consider editing your keyboard when the user toggles a setting button or navigates to a new page – this is both faster and smoother than sending a whole new message and deleting the previous one." |
| T5 | When the bot waits for typed input, the input field shows a placeholder that says what to type. | TGF: "You can also customize the text placeholder in the input field by setting the input_field_placeholder parameter." |
| T6 | Every message from the user gets a reply: text, sticker, photo, voice, a command the bot does not know. | EM: "The very worst error messages are those that don't exist." |

## P: platform guidelines from the platform vendor

Use when the spec's platform has no section in this file, or for the parts of a
Telegram bot that the T checks do not cover (Mini Apps). Read only the pages
that match the spec's screens. In the "Rule" column write `P` and the page URL.
Each URL below answered HTTP 200 on 2026-10-14; their content is not encoded
here.

| Platform | Official guideline |
|---|---|
| iOS, iPadOS, macOS, watchOS | Apple Human Interface Guidelines: https://developer.apple.com/design/human-interface-guidelines/ |
| Android | Android design: https://developer.android.com/design and Material Design 3: https://m3.material.io/ |
| Web | WCAG 2.2: https://www.w3.org/TR/WCAG22/ |
| Telegram Mini App | Telegram Mini Apps: https://core.telegram.org/bots/webapps |

## R: the repo's own UI rules

Each UI rule in the repo's `CLAUDE.md`, `AGENTS.md`, style or design guide is a
check. In the "Rule" column write `R` and the file path. A repo rule wins over
a general rule in this file.

## E: error and empty states (EM)

| Code | Check | Source quote |
|---|---|---|
| E1 | Every error the spec names has a user text. | EM: "The very worst error messages are those that don't exist." |
| E2 | The text says what exactly went wrong. | EM: "Provide descriptions of the exact problems to help users understand what happened." |
| E3 | The text says what to do next. | EM: "Merely stating the problem is also not enough; offer some potential remedies." |
| E4 | The user fixes the input; the user does not start the task again. | EM: "Let users correct errors by editing their original action instead of starting over." |
| E5 | No jargon or codes in the text. | EM: "Avoid technical jargon and use language familiar to your users instead." |
| E6 | Every list, report or history has an empty state: what it is and how to fill it. | E1 and E3 applied to "no data yet". |

## M: microcopy, any UI language

Check each user text as a native reader of the UI language reads it.

| Code | Check | Source quote |
|---|---|---|
| M1 | Plain words that the user knows. No internal terms, codes or field names. | NH: "Match Between the System and the Real World". EM: "Avoid technical jargon and use language familiar to your users instead." |
| M2 | One term per concept, and one label per action, in all texts and buttons. | NH: "Consistency and Standards". WCAG 3.2.4: "Components that have the same functionality within a set of web pages are identified consistently." |
| M3 | A button label names its action when the context does not make the action clear. | CW W3: "Will users associate the correct action with the result they're trying to achieve?" |
| M4 | The form of address and the tone are the same in all texts. | NH: "Consistency and Standards" |
| M5 | Numbers carry units, and each unit is written the same way in all texts. | NH: "Consistency and Standards" |

## A: accessibility (WCAG)

| Code | Check | Source quote |
|---|---|---|
| A1 | A button or message that is only an emoji, an icon or an image also has text. A chart or photo that the bot sends has a text summary. | WCAG 1.1.1: "All non-text content that is presented to the user has a text alternative that serves the equivalent purpose" |
| A2 | No state or meaning is shown only by colour or by a coloured emoji (for example a green or red circle for "on target"). | WCAG 1.4.1: "Color is not used as the only visual means of conveying information, indicating an action, prompting a response, or distinguishing a visual element." |

## Severity (SEV)

| Value | SEV wording |
|---|---|
| 0 | "I don't agree that this is a usability problem at all" |
| 1 | "Cosmetic problem only: need not be fixed unless extra time is available on project" |
| 2 | "Minor usability problem: fixing this should be given low priority" |
| 3 | "Major usability problem: important to fix, so should be given high priority" |
| 4 | "Usability catastrophe: imperative to fix this before product can be released" |

SEV: severity "is a combination of three factors": frequency, impact and
persistence. Do not report a finding at 0.
