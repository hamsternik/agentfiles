# Decision queue

Every open decision for the owner is one row here, with a default, an owner and a date. A human or an agent adds a row
with `dqueue add` when the owner must decide something.
The owner decides; the one who gets the answer records it with `dqueue decide D<nn> "<answer>"` and acts.
After 2 h with no answer, `dqueue default D<nn>` takes the default and writes `default taken <YYYY-MM-DD HH:MM UTC>: <decision>`.
Never a default for a deletion, a plan or spec, a rule text, a commit or push, or a write to a shared or external system.
To change a decision, run `dqueue add … --replaces D<nn>`: the old row becomes obsolete, the new row opens in its place.
A decided, obsolete or dropped row stays 7 days in the table, then `dqueue close` moves it to "Closed".

`status` = `open`, `decided <YYYY-MM-DD>: <answer>`, `default taken <YYYY-MM-DD HH:MM UTC>: <decision>`, `obsolete <YYYY-MM-DD>: replaced by D<nn>`, or `dropped`.

Each `item` starts with its short title: `**<title>** — <details>` (`dqueue add --title`, at most 8 words). In a message, write
each D-id with its title; `dqueue ref D<nn> …` prints them.

Ids are stable references: never rename or reuse an id. `dqueue add` takes the next id (`dqueue next-id`: the highest `D`
number in both tables + 1). A closed row gets the next free `C` id; its old `D` id stays in the column "ref".

| id | opened | item | scope | default if no answer | owner | status |
|---|---|---|---|---|---|---|

## Closed

| id | ref | opened | item | status |
|---|---|---|---|---|
