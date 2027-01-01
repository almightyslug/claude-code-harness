# The decision page

The decision page shows the owner the decisions that are expensive to change.

## The form of the page

The page is `decision-page.md` in the cycle folder. Write it in the language of the owner, also each text that this file gives in English.

It has these parts in this order. The parts 1, 2 and 3 are always there. Each other part is there when it has content.

1. Today, After, Risk level. The level has its reason.
2. Needs your decision: each finding that is open after round 2 of the logic review, and each fix that reverses a decision of the owner. Each entry says what happens today, the recommended answer and its cost.
3. Changed since you approved the design: each point of `design-approved.md` that the spec changes, drops or contradicts, also a small one, with what it was, what it is now and why.
   - When the cycle folder has no `design-approved.md`, compare with `spec-approved.md`. When it has neither file, the part says that there is no earlier version to compare with.
   - When the comparison shows no difference, the part says that nothing changed.
   - A thing that the spec adds is outside this part. It stands on the page when "What goes on the page" puts it there, else in the list of the other decisions.
4. Decisions that are expensive to change: the decision with its consequence, the reason, the other way and why it lost.
5. Already decided by you.
6. What stays open.
7. Read yourself, for the risk level high: two or three places. Before the code exists, name them in words.
8. Where the rest is, with this sentence:

   ```text
   The full spec: <path>. <n> smaller decisions that are not on this page, each with the reason: <path of the list>. This page: <path>.
   ```

The entries of the parts 2 and 4 have one numbering through both parts. The entries of the second agent that stay open stand below the page and continue this numbering.

Write each answer of the owner to a point of the page into the contract, as a `decision` item with the words of the owner. A finding with such an item is closed.

## Find the candidates

A candidate is a decision that can belong on the page. Ask these six questions about the change. Word each candidate like the good example, which says what happens to a person or a system.

| Question | Bad | Good |
|---|---|---|
| Does undo need moved data or several repositories? | "The build results go into a new table." | "The build results go into their own table. To undo this later, the results of every finished build must be moved." |
| Does somebody get a new access, or does data go to a new place? | "The worker gets the read role." | "The worker can read the invoices of all customers. Before, only the accounting service could." |
| Does other code build on it? | "The export returns a list of objects." | "Each program that reads the export depends on this format. A later change breaks them until each one is updated." |
| Can a person no longer do what they expect? | "Expired drafts are cleaned up." | "A draft that nobody opened for 30 days is deleted, and its author cannot get it back." |
| Does work come again and again? | "The certificate is renewed by hand." | "Every 90 days somebody must renew the certificate. When nobody does it, sign-in stops." |
| Does a known risk stay open? | "A limit for sign-in is a later change." | "Until the next change, somebody can try passwords without a limit." |

## What goes on the page

- The main choice of the change stands on the page, always.
- Another candidate stands on the page when all three conditions hold:
  1. This change brings it.
  2. Somebody could really want another way.
  3. It is expensive when the chosen way proves wrong (data or money lost, an access that somebody must not have, personal data without an end, people who cannot work until somebody acts, a large part built again).
- An earlier answer of the owner that accepts a loss, a limit or a risk stands on the page. Each other earlier answer stands in the list of the other decisions.

Each other candidate goes into the list.

## The four signs

A candidate of the list moves to the page when it has one of these signs:

1. The two choices differ: of the author and the second reader, one put it on the page and the other left it off.
2. The reason names somebody or something that catches the harm later.
3. The reason has no place: no place in the spec shows it.
4. The spec names a harm and the reason denies it.

## The risk level

| Level | Sentence |
|---|---|
| low | "If this is wrong, one edit repairs it, and nobody loses data, money or access." |
| usual | "If this is wrong, people notice it, and a normal fix repairs it with no lost data." |
| high | "If this is wrong, data or money is lost, somebody gets an access that they must not have, people cannot work, or the owner does not learn of a decision." |

## The length

The page has no length limit. In each part, the entry with the worst consequence stands first.

## The list of the other decisions

`decision-list.md` in the cycle folder, in the language of the owner, holds each candidate that is not on the page. Each entry has four facts:

1. The decision.
2. The condition of "What goes on the page" that is not true.
3. The reason.
4. The place in the spec that shows it.

The list also holds the answers of the owner that accept no loss, limit or risk. The owner can read it, and part 8 of the page names its path.

## The first page

At the end of the brainstorming, before the spec, write the page by the same rules without the parts 2, 3 and 8. The owner approves it, and the approved text goes word for word into `design-approved.md` of the cycle folder. The spec does not exist yet, so no second agent reads this first page.
