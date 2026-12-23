# Project profile format

The project profile describes the system of one project: the zones where code runs, the people, the data, the components and the flows between them. It is the file project-profile.yaml at the root of the repository, next to a copy of this schema.

## Top-level keys

| Field | Required | Meaning |
| --- | --- | --- |
| `schema` | yes | The version of the profile format. The only value is 2. Fixed value: `2`. |
| `name` | yes | The name of the project. |
| `description` | yes | One or two sentences that say what the project is. |
| `languages` | yes | The ISO 639-1 codes of the languages of the texts that a person sees. |
| `zones` | yes | The places where code runs, each with who can send to it. |
| `people` | yes | The groups of people who start flows or get their results. |
| `data` | yes | The data that the project keeps or moves, each item with its class. |
| `components` | yes | The programs, datastores and services of other parties of the project. |
| `flows` | yes | The calls and messages from a starter to a target, with the datastores that each one changes. |

## zones

The places where code runs, each with who can send to it.

| Field | Required | Meaning |
| --- | --- | --- |
| `access` | yes | Who is in the zone and can send to its components. |
| `description` | no | A free text about this object for a person. |

### Values of `access`

| Value | Meaning |
| --- | --- |
| `local` | only people and programs on this machine are in the zone and can send to its components |
| `private` | only members of a closed network or a VPN are in the zone and can send to its components |
| `internet` | anyone on the internet is in the zone and can send to its components, also when a component then refuses |

## people

The groups of people who start flows or get their results.

| Field | Required | Meaning |
| --- | --- | --- |
| `zone` | yes | The zone from which this group sends. |
| `description` | no | A free text about this object for a person. |

## data

The data that the project keeps or moves, each item with its class.

| Field | Required | Meaning |
| --- | --- | --- |
| `class` | yes | Who may see this data. |
| `description` | no | A free text about this object for a person. |
| `gives` | no | What a person who has this data can do with it, and for how long. |

### Values of `class`

| Value | Meaning |
| --- | --- |
| `public` | data that anyone may see |
| `internal` | data of the project with no special rule |
| `restricted` | data that only a named group of people may see |
| `personal` | data that identifies a person |
| `secret` | keys, tokens and passwords |

## components

The programs, datastores and services of other parties of the project.

| Field | Required | Meaning |
| --- | --- | --- |
| `kind` | yes | What sort of component this is. |
| `zone` | yes | The zone where the component runs. |
| `description` | no | A free text about this object for a person. |
| `keeps` | no | The data items that this datastore keeps. |
| `transactional` | no | true: the writes of one action are applied as a whole or not at all. false: a stopped action can leave a part of its writes. |
| `host` | no | For a component of the kind external: the DNS name that a call to this component goes to. |
| `schedule` | no | For a component of the kind job: a cron expression of five fields, in UTC, at whose minutes the job runs. |
| `before_start` | no | For a component of the kind job: true when the job runs before the services start. |
| `input_by` | no | The people and services whose content the component reads, also when another component delivers it, for example "authors of web pages". An empty list means that the component reads only files of the developer. |
| `accepted` | no | What is permitted by design in this component, or a limit that the owner accepts. Each entry is a name and a text. |

### Values of `kind`

| Value | Meaning |
| --- | --- |
| `service` | runs all the time and answers requests |
| `job` | starts on an event, a schedule or a command, does its work and ends |
| `datastore` | keeps state: a database, files |
| `external` | a service or a program that another party owns and runs |
| `llm` | an external language model; its answer is untrusted input |

## flows

The calls and messages from a starter to a target, with the datastores that each one changes.

| Field | Required | Meaning |
| --- | --- | --- |
| `from` | yes | The group of people or the component that starts the flow. |
| `to` | yes | The group of people or the component that gets the flow. |
| `description` | no | A free text about this object for a person. |
| `auth` | no | How the target knows the sender. |
| `carries` | no | The data items that the flow moves. |
| `writes` | no | The datastores that this flow changes. |
| `path` | no | For a flow to a service: the path of the entry that the flow uses; it starts with /. |

### Values of `auth`

| Value | Meaning |
| --- | --- |
| `none` | the target accepts each sender that can reach it |
| `token` | a secret string in the request |
| `signature` | the request is signed with a shared key |
| `session` | the sender signed in earlier and holds a session |
