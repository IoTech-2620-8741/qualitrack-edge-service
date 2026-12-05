# Architecture Decision Records

This document records the decisions that shape the QualiTrack Edge Service.
The records are concise and focus on decisions that affect the boundaries of
the service, its contracts with the nodes and the cloud, and its operation on
the local station.

The records were written when the decisions were made, during the
implementation of the Edge stories of the QualiTrack Report (TS53–TS64). New
records are appended rather than rewriting an accepted decision. If a decision
changes, a new ADR supersedes the earlier record and links the two.

## ADR format

Each record includes:

- **Status**: `Accepted`, `Superseded`, or `Deprecated`
- **Date**: the date the decision was made
- **Context**: the problem and constraints
- **Decision**: the chosen approach
- **Consequences**: important benefits and trade-offs
- **Alternatives considered**: credible options that were not selected

## ADR-0001: Organize the Edge in the IAM, Tracking and Shared contexts

- **Status**: Accepted
- **Date**: 2026-11-03
- **Amended by**: ADR-0015, which moves the cloud synchronization to the Sync context;
  ADR-0017, which gives Shared an interfaces layer for the health of the Edge;
  ADR-0019, which adds the Dashboard context for the operators of the station

### Context

The Edge identifies the ESP32 nodes, receives their telemetry, keeps it until
the cloud accepts it and hands each node its configuration. The report
evaluates the alerts in the cloud, not in the Edge (5.6). The first scaffold
also had empty Compliance & Alerting and Laboratory folders.

### Decision

Structure the service as two bounded contexts and a shared kernel, following
the course example:

- **IAM** owns the identity and API key of each node.
- **Tracking** owns the readings, the actions, their synchronization, the local
  copy of the cloud registry and the profiles. It is the Edge counterpart of
  the Tracking & Telemetry context of the cloud.
- **Shared** holds infrastructure without domain: the SQLite database, the
  session with the cloud and the synchronization thread.

Each context has domain, application, infrastructure and interface layers;
Tracking also has an integration layer for its anti-corruption layer.

### Consequences

- Responsibilities follow the report and the cloud platform.
- No context exists without behavior; the alerts stay in the cloud.
- Tracking concentrates most of the behavior of the Edge.

### Alternatives considered

- Keeping Compliance & Alerting and Laboratory contexts in the Edge, which
  would have duplicated cloud behavior or stayed empty.
- Contexts named after the routes of the report (monitoring, control,
  configuration), which would have split one model across three contexts.

## ADR-0002: Use SQLite with Peewee for the local store

- **Status**: Accepted
- **Date**: 2026-11-03

### Context

The Edge must keep the registered nodes, the pending telemetry and the copies
of the cloud on a Raspberry Pi, and keep them while the internet connection is
down (report 4.1.3, TS60).

### Decision

Use SQLite as the local database and Peewee as the ORM, as the course example
and the report do. ORM models and repository implementations live in the
infrastructure layer; domain entities and repository protocols do not depend
on them.

### Consequences

- The station needs no database server.
- The repository boundary allows the persistence technology to change.
- SQLite expects one writing process, so the service runs with a single
  worker process (ADR-0010).

### Alternatives considered

- PostgreSQL or MySQL on the station, which adds a server to operate.
- Files or an in-memory queue, which do not give transactions or durability.

## ADR-0003: Authenticate the nodes with an API key on every request

- **Status**: Accepted
- **Date**: 2026-11-03
- **Amended by**: ADR-0016, which keeps a SHA-256 verifier instead of PBKDF2;
  ADR-0018, which also takes the key from `Authorization: Bearer`

### Context

The ESP32 nodes send data unattended and must be identified before the Edge
accepts it (TS53, TS54, SP07). The course example authenticates devices with a
paired API key; another reference project issues a token after a sign-in with
the MAC address.

### Decision

Each request carries the `device_id` of the node and its API key in the
`X-API-Key` header. IAM keeps a salted PBKDF2 verifier of the key and checks
it on every request. `POST /api/v1/auth/sign-in`, the route of the report,
reports whether the credentials are valid and the type of the node. The
`device_id` is the identifier with which the cloud registers the node for the
Edge (`sensorExternalId`).

### Consequences

- The firmware sends the same headers on every request and manages no token.
- The API key is a secret that must be provisioned (ADR-0004).
- The node identifier matches the cloud registry without translation.

### Alternatives considered

- Sign-in with the MAC address and a token, where the MAC address is not a
  secret.
- Sign-in with the API key and a token, which adds token renewal to the
  firmware.

## ADR-0004: Register the nodes with Flask commands

- **Status**: Accepted
- **Date**: 2026-11-03
- **Amended by**: ADR-0020, which also lets a signed-in operator register the nodes from the dashboard

### Context

The cloud does not keep the API keys of the nodes, so the local station must
register them. The course example does not expose registration over HTTP.

### Decision

`flask devices register <device_id> <type>` generates a random API key, shows
it once to write it to the firmware and stores only its verifier.
`rotate-key`, `revoke` and `list` complete the lifecycle. None of these
operations is exposed over HTTP.

### Consequences

- The keys are never stored in clear and never travel over the local network
  except from the node.
- Registering a node needs access to the station.
- A lost key is replaced with `rotate-key`.

### Alternatives considered

- A seed file with the keys in clear.
- A single test node defined in the settings, which serves only development.

## ADR-0005: Connect to the cloud with the account of an operator

- **Status**: Superseded by ADR-0014
- **Date**: 2026-11-03

### Context

The cloud accepts the telemetry of the Edge on its REST API with a user token;
the report states that the Edge uses the account of an operator and that
device credentials are pending (5.6).

### Decision

The shared `CloudSession` signs in with `CLOUD_USERNAME` and `CLOUD_PASSWORD`,
sends the JWT as a Bearer token and signs in again once when the cloud answers
`401`. It reports unreachable clouds, rejected credentials and laboratories
that are not ready with their own errors. Production requires `https`.

### Consequences

- The Edge uses the endpoints the cloud already has.
- The operator account must have changed its first password and its
  laboratory must have an active subscription.
- The password lives in the settings of the station, outside version control.

### Alternatives considered

- Device credentials in the cloud, which the cloud does not offer yet.

## ADR-0006: Keep the cloud registry and the profiles in Tracking

- **Status**: Accepted
- **Date**: 2026-11-03
- **Amended by**: ADR-0011, which keeps only the nodes registered in this Edge;
  ADR-0015, which moves the registry and the copy of the profiles to Sync

### Context

The routes of the cloud need the laboratory, the environment and the
equipment identifier of each node. The nodes also need the profile they apply
while the cloud is unreachable (TS64).

### Decision

Tracking keeps a local copy of the IoT devices of the laboratory
(`MonitoredDevice`) and of the profile of each one (`EnvironmentalProfile`).
Cloud gateways in its infrastructure layer read them and translate the cloud
resources into Tracking concepts. Each copy is replaced only when the cloud
answered completely. IAM keeps only the local identity and key, so a node
signs in even when the cloud is unreachable.

### Consequences

- Tracking builds the routes of the cloud without asking IAM.
- The nodes keep their last configuration while the cloud is unreachable.
- A node that the registry does not place in an environment waits.

### Alternatives considered

- Adding the cloud identifiers to the IAM device and refusing nodes the cloud
  does not know, which stops every node while the cloud has never answered.

## ADR-0007: Synchronize with the cloud in a background thread

- **Status**: Accepted
- **Date**: 2026-11-03

### Context

The registry, the profiles and the pending telemetry must flow between the
Edge and the cloud without anyone running them, also when no node is sending
data.

### Decision

`CloudSyncScheduler` runs, every `CLOUD_SYNC_INTERVAL_SECONDS`, the device
registry, then the profiles, then the pending telemetry, each with its own
database connection. A failed task is logged and retried in the next cycle.
The serving process starts it (`python app.py` or `wsgi.py`); `flask`
commands never start it, and `flask cloud sync` runs the same tasks on demand.

### Consequences

- The synchronization does not depend on the traffic of the nodes.
- The order gives each record the route of its node before it is sent.
- The service runs one process, so only one thread synchronizes.

### Alternatives considered

- Checking the interval before each request, which stops synchronizing when
  no node sends data.
- Manual synchronization only.

## ADR-0008: Receive the metrics of one moment together and identify each reading as the cloud does

- **Status**: Accepted
- **Date**: 2026-11-03

### Context

A container monitor measures temperature, humidity, luminosity and RFID tags
in the same cycle (TS56). The cloud receives one metric per request and
identifies a reading by its device, metric and time, and an action by its
device, action and time (report 5.6).

### Decision

A reading request carries the metrics measured at one moment, each optional
but at least one. The Edge stores one record per metric, with the same
identity as the cloud. A retry with the same data returns the stored records
with `200 OK`; a retry with different data returns `409 Conflict` and stores
nothing of the request, in one SQLite transaction.

### Consequences

- The firmware makes one request per cycle.
- The synchronization maps each record to one cloud request.
- The node supplies the measurement time, which must be reliable (NTP).

### Alternatives considered

- One metric per request, which multiplies the requests of the container
  monitor.
- A device-generated event identifier, which the cloud does not use.

## ADR-0009: Apply the rules of the cloud before storing

- **Status**: Accepted
- **Date**: 2026-11-03

### Context

A record the cloud rejects after the Edge accepted it can only be marked as
rejected. The node should learn about invalid data when it sends it.

### Decision

The Tracking domain applies the rules of the Tracking & Telemetry context of
the cloud: the node type reports the metric, numeric values are finite, motion
is 0 or 1, tags have up to 120 characters, actions have a complete cause based
on a metric with thresholds, times are timezone-aware and at most 5 minutes in
the future, and profiles have valid thresholds and rules. Pydantic validates
the shape of each request at the HTTP boundary.

### Consequences

- Invalid data is answered with `400 Bad Request` at the moment it is sent.
- The rules must follow the cloud when the cloud changes them.

### Alternatives considered

- Storing everything and letting the cloud reject it during the
  synchronization.

## ADR-0010: Deploy with Docker Compose and Gunicorn

- **Status**: Accepted
- **Date**: 2026-11-03
- **Amended by**: ADR-0021, which adds Caddy to serve the dashboard over HTTPS;
  ADR-0022, which adds the Mosquitto broker that receives the telemetry of the nodes

### Context

The report deploys the Edge on a Raspberry Pi 4 with Docker Compose: the
service `qualitrack-edge` runs the Edge REST API on Gunicorn and the volume
`qualitrack-data` keeps the local database (4.1.3.4).

### Decision

A multi-architecture `python:3.13-slim` image runs Gunicorn without root with
one worker process and several threads. `docker-compose.yml` fixes the
production values, reads the rest from `.env.production`, keeps the database
in the named volume `qualitrack-data`, restarts the service with the station
and rotates its logs. CI runs the compose file and builds the image for
`linux/arm64`.

### Consequences

- The readings survive a restart or the recreation of the container.
- The same image runs on the station and on development machines.
- One worker serves the nodes; threads handle concurrent requests.

### Alternatives considered

- Running Gunicorn directly on the operating system with systemd, which
  diverges from the report.
- Several worker processes, which SQLite and the synchronization thread do not
  support.

## ADR-0011: Keep only the nodes registered in this Edge

- **Status**: Accepted
- **Date**: 2026-11-03
- **Amended by**: ADR-0014: the cloud now sends only the devices of this Edge
  Gateway and the Edge caches all of them, also before they are enrolled

### Context

The cloud lists the equipment of the whole laboratory, and the laboratory may
have nodes in environments that another local station serves. Copying them
made the Edge read one profile per node of the laboratory every cycle, a load
the Raspberry Pi of the station does not need. The cloud has no list of
equipment per environment.

### Decision

The Edge keeps only the nodes registered in it with `flask devices register`.
Tracking asks IAM for their identifiers through its anti-corruption layer
(`registered_device_ids`), keeps from the cloud registry only those nodes and
reads the profiles of those nodes only. Revoked nodes stay, so the records
they sent before can still be synchronized. `flask cloud sync` names the nodes
registered in the Edge that the cloud does not have.

### Consequences

- The station reads one profile per own node, whatever the size of the
  laboratory.
- No setting or cloud change is needed, and a node keeps working when the
  cloud moves it to another environment.
- The list of equipment is still downloaded whole, in one request per cycle.
- A node registered with an identifier the cloud does not have waits until
  the identifiers match.

### Alternatives considered

- Environment identifiers in the settings of the station, which must be
  looked up and kept by hand and lose a node that changes environment.
- A list of equipment per environment in the cloud, which needs a change and
  a deployment of the cloud and still needs the environments of each station.

## ADR-0012: Delete the telemetry the cloud answered long ago

- **Status**: Accepted
- **Date**: 2026-11-04

### Context

The Edge stored every reading and action in SQLite and kept it after the cloud
answered. Nothing deleted a record, so the database of the Raspberry Pi grew
with every reading until the SD card was full. With 15 nodes that send every
10 seconds that is about 390,000 records a day, and a full card makes the Edge
lose the readings it receives.

### Decision

The background synchronization deletes the records the cloud already answered:
`SYNCED` ones after `SYNCED_RETENTION_DAYS` (7 by default) and `REJECTED` ones
after `REJECTED_RETENTION_DAYS` (90 by default), counted from the moment the
Edge received them. `PENDING` records are never deleted. It runs after the
synchronization of the pending records, at most once an hour, and deletes in
batches of 2,000 records, each in its own short transaction with a pause of
50 ms, so the nodes that send readings wait for the single SQLite writer for
a moment only. It is active by default.

### Consequences

- The database stops growing with the synchronized telemetry. SQLite reuses
  the freed pages, so the file keeps its size instead of shrinking.
- The cloud is the only copy of a reading after 7 days. If it accepted a
  reading and lost it, the Edge cannot send it again.
- A retry of the same observation after the retention period would be stored
  as new; the nodes retry within minutes, so this does not happen.
- `PENDING` records have no expiry, so a node the registry never places in an
  environment, or a cloud that never accepts a record, still makes the
  database grow. `flask cloud pending` shows the count.
- The first purge of a station with a large backlog takes longer, in many
  batches.

### Alternatives considered

- Deleting each record when the cloud accepts it, which leaves no local copy
  for diagnosing a cloud problem.
- One `DELETE` for everything old, which holds the SQLite writer for seconds
  and stops the nodes from sending.
- A size limit on the database instead of an age, which would delete
  `PENDING` records or need a rule to choose which ones.

## ADR-0013: Read the devices of the environments the station serves

- **Status**: Superseded by ADR-0014
- **Date**: 2026-11-08
- **Amends**: ADR-0011

### Context

In the review of the Edge, the course asked for the devices to be read per
environment and not per laboratory. ADR-0011 already keeps only the nodes
registered in the Edge, but the Edge still downloads the equipment of the
whole laboratory every cycle. The cloud now lists the equipment of one
environment (`GET /laboratories/{laboratoryId}/environments/{environmentId}/equipments`),
and `?iot=true` keeps only its IoT devices.

### Decision

The optional setting `CLOUD_ENVIRONMENT_IDS` lists the cloud environments the
station serves, such as `3` or `3,5`. When it is set, the registry asks the
cloud for the IoT devices of each of those environments only. When it is
empty, the registry reads the equipment of the laboratory, as before. In both
cases Tracking keeps only the nodes registered in this Edge (ADR-0011). If the
cloud refuses one environment (for example, 403 for an environment of another
laboratory), the registry of that cycle stops and the local copy is kept.

### Consequences

- A station with its environments set downloads only their devices, whatever
  the size of the laboratory.
- Stations that do not set it keep working without changes.
- A node the cloud moves to an environment the station does not list leaves
  the local registry until the setting is updated; its records wait as
  `PENDING`.

### Alternatives considered

- Making the setting required, which breaks the stations already deployed.
- Filtering the laboratory list by environment in the Edge, which still
  downloads the equipment of the whole laboratory.

## ADR-0014: Authenticate as an Edge Gateway and read its devices from the cloud

- **Status**: Accepted
- **Date**: 2026-11-10
- **Supersedes**: ADR-0005 and ADR-0013
- **Amends**: ADR-0011
- **Amended by**: ADR-0019, which moves the credentials of the Edge Gateway from the settings to the dashboard

### Context

The Edge signed in with the account of an operator (ADR-0005) and listed in
`CLOUD_ENVIRONMENT_IDS` the environments it served (ADR-0013). The station kept
the password of a person, and the environments had to be looked up and typed
by hand. The cloud now registers each Edge Gateway as equipment of the
laboratory, places it in an environment and issues an API key for it. In the
review of the Edge, the course also set a limit of 15 IoT devices per Edge,
with several Edges in one environment when it has more devices.

### Decision

The Edge authenticates with `CLOUD_DEVICE_ID`, the identifier of its Gateway
in the cloud, and `CLOUD_API_KEY`, sent in the `X-API-Key` header of every
request. It reads its devices from
`GET /api/v1/edge-gateways/{deviceId}/iot-devices`. The cloud decides which
devices that is: the IoT devices of the environment of the Gateway,
distributed by identifier among the Gateways of that environment, 15 for each
one. The Edge caches every device the cloud sends, also the ones not yet
registered in its IAM, so a node can enroll with `POST /api/v1/devices/enroll`
(development only) when the cached registry has it with the same type, in an
environment and operational. `CLOUD_ENVIRONMENT_IDS`, `CLOUD_USERNAME` and
`CLOUD_PASSWORD` are no longer read.

### Consequences

- The station keeps no password of a person, and the environment comes from
  the cloud instead of a setting.
- The limit of 15 devices and the distribution live in the cloud only; the
  Edge does not need a change when the rule changes.
- The API key is shown once in the cloud. A lost key needs a new one, and the
  Gateway must be placed in an environment and operational to receive it.
- When a device leaves the environment, the devices after it may move to
  another Gateway of the environment and must enroll again in that Edge.
- A `CLOUD_ENVIRONMENT_IDS` line left in the settings of a station is ignored.

### Alternatives considered

- Keeping `CLOUD_ENVIRONMENT_IDS` as an optional filter, which duplicates what
  the API key already tells the cloud and can contradict it.
- Linking each device to a Gateway by hand in the cloud, which adds a step
  for the user that the cloud can work out.

## ADR-0015: Split the cloud synchronization into the Sync context

- **Status**: Accepted
- **Date**: 2026-11-12
- **Amends**: ADR-0001, ADR-0006

### Context

Tracking concentrated most of the behavior of the Edge (ADR-0001). It had two
responsibilities that change for different reasons: attending the nodes, which
must work while the cloud is unreachable, and exchanging data with the cloud,
which exists only when the synchronization is enabled. The Edge sends nothing
to the nodes: each node asks for its configuration.

### Decision

Add the **Sync** bounded context and leave in Tracking only what attends the
nodes:

- **Tracking** receives the readings and the actions, keeps them with their
  synchronization status and hands each node the profile it applies, with its
  thresholds and actuation rules.
- **Sync** owns the exchange with the cloud: the local copy of the cloud
  registry (`MonitoredDevice`), the copy of the profiles, the sending of the
  pending records, their deletion (ADR-0012), the cloud gateways and the
  `flask cloud` commands. It also owns the enrollment of the nodes the cached
  registry authorizes (`POST /api/v1/devices/enroll`, ADR-0014), in its own
  `sync_api` blueprint.

Sync is a conformist of Tracking: it uses the entities and the repository
contracts of Tracking directly, and it has its own anti-corruption layer with
IAM to know the nodes of this Edge. Tracking does not depend on Sync, and a
test checks it. Shared keeps the session with the cloud and the
synchronization thread. The routes, the commands, the settings and the tables
do not change.

### Consequences

- Tracking has no cloud code and behaves the same with the synchronization
  disabled.
- A change in the model of Tracking can change Sync, which accepts it instead
  of translating it.
- The synchronization status stays in the records of Tracking, because it is
  stored with each one; Sync changes it through `synchronized`.
- The loggers of the cloud gateways are now named `sync.infrastructure.*`.

### Alternatives considered

- An anti-corruption layer between Sync and Tracking, which duplicates the
  readings, the actions and the profiles for one process and one database.
- Moving the cloud registry to IAM, which ADR-0006 already rejected.
- Evaluating the thresholds in the Edge, which the report leaves to the cloud
  and to the nodes (ADR-0001).

## ADR-0016: Verify the API keys of the nodes with SHA-256

- **Status**: Accepted
- **Date**: 2026-11-13
- **Amends**: ADR-0003

### Context

The Edge checks the API key of a node on every reading, action and
configuration request (ADR-0003). It kept a PBKDF2 verifier with 310,000
iterations, which costs about 50 ms on a desktop computer and several times
more on the Raspberry Pi. With 15 nodes sending every 10 seconds
(ADR-0012) that is a constant load on the four Gunicorn threads, and anyone on
the local network who knows a `device_id` can call `POST /api/v1/auth/sign-in`
in a loop to keep them busy. A slow, salted hash protects secrets that can be
guessed; the Edge generates every key with 256 random bits
(`flask devices register`, `rotate-key` and the enrollment).

### Decision

New verifiers are the SHA-256 digest of the key, stored as `sha256$<digest>`
and compared in constant time. A verifier stored before as
`pbkdf2_sha256$...` is still read and accepted, so no node has to be
registered again; `flask devices rotate-key` replaces it with a SHA-256 one.

### Consequences

- Checking a key costs microseconds, so the requests of the nodes and the
  sign-in no longer compete for the CPU of the Raspberry Pi.
- The development `TEST_DEVICE_API_KEY` is chosen by hand and gets no
  stretching; it must stay out of production, as the configuration already
  requires.
- Nodes registered before keep the PBKDF2 cost until their key is rotated.

### Alternatives considered

- Fewer PBKDF2 iterations, which keeps a cost that buys nothing for random
  keys.
- Rate limiting the sign-in, which needs shared state between the Gunicorn
  threads and does not lower the cost of the legitimate requests.
- Upgrading the verifier on the next successful sign-in, which writes to the
  database in the authentication path.

## ADR-0017: Report the health of the Edge at GET /api/v1/health

- **Status**: Accepted
- **Date**: 2026-11-14
- **Amends**: ADR-0001
- **Amended by**: ADR-0019, which also counts an Edge that is not linked as `degraded`

### Context

The local station runs unattended. Docker restarts the container when
Gunicorn exits, but it cannot tell a process that runs from one that works,
and the CI waited for the service by expecting a `401` from the sign-in. The
Edge must keep serving the nodes while the cloud is unreachable (ADR-0007), so
a cloud outage is not a failure of the station, but the technicians need to
see it.

### Decision

`GET /api/v1/health`, in a new interfaces layer of Shared, because the health
of the Edge is not the behavior of any context:

- `EdgeHealthCheck` reads the schema of the SQLite database and the last cycle
  that `CloudSyncScheduler` keeps in memory: when it ended and which tasks
  failed. It runs no counts.
- The status is `unavailable` with `503` when the database cannot be read;
  `degraded` with `200` when the synchronization is enabled and its last cycle
  had a failed task, its thread stopped, or no cycle ended in three
  intervals; `ok` with `200` otherwise.
- It needs no API key and answers states and one time, never identifiers,
  keys or error messages.
- The image declares a `HEALTHCHECK` that calls it every 30 seconds with the
  Python of the image, which has no curl; the CI waits on it.

### Consequences

- `docker compose ps` shows whether the Edge works, and the CI checks the
  same thing the station does.
- A cloud outage keeps the container healthy; only the response shows it.
- Docker does not restart an unhealthy container by itself, so the status
  reports a broken database but does not repair it.
- Gunicorn logs each check, about 2,900 lines a day, within the 30 MB of logs
  that `docker-compose.yml` keeps.
- The pending records stay in `flask cloud pending`, because counting them
  every 30 seconds would scan the telemetry tables on the Raspberry Pi.

### Alternatives considered

- Answering `503` while the cloud fails, which would mark the station
  unhealthy during the outages it is built to survive.
- Requiring an API key, which Docker would need to keep in the image or its
  settings.
- Installing curl in the image for the `HEALTHCHECK`, which adds a package
  only for it.
- Including the pending counts in the response, which adds a query of the
  largest tables to every check.

## ADR-0018: Accept the API key of a node as a Bearer token

- **Status**: Accepted
- **Date**: 2026-11-15
- **Amends**: ADR-0003

### Context

The nodes are built on the Modest IoT Nano Framework of the course, whose
`HttpGatewayClient` sends requests with only two headers: `Content-Type` and
`Authorization`, with any value. The Edge read the API key of a node only from
`X-API-Key`, so every node needed its own HTTP client to reach it, outside the
framework.

### Decision

The sign-in, the readings, the actions and the configuration take the key from
`X-API-Key` or, when that header is missing, from `Authorization: Bearer <key>`.
Any other `Authorization` scheme, or an empty token, counts as a missing key.
When both headers arrive, `X-API-Key` wins. The key is checked in the same way
whichever header brings it.

### Consequences

- A node calls `setAuthorizationHeader("Bearer <key>")` on the framework's
  `HttpGatewayClient` and needs no client of its own.
- Nodes and tools that send `X-API-Key` keep working unchanged.
- The error for a request without a key stays `Missing X-API-Key`, so clients
  that read it do not change.

### Alternatives considered

- A node-specific HTTP client in each firmware, which the course asks to avoid
  when the framework already covers the case.
- Changing the framework to add custom headers, which would leave the nodes on
  a copy of the framework instead of the one in the Arduino Library Manager.
- Accepting only `Authorization`, which would break the nodes and scripts that
  already send `X-API-Key`.

## ADR-0019: Link the Edge to its Edge Gateway from the dashboard

- **Status**: Accepted
- **Date**: 2026-11-29
- **Amends**: ADR-0001, ADR-0014, ADR-0017

### Context

The credentials of the Edge Gateway lived in `.env.production`, so linking or
changing them meant editing the station over SSH. The cloud shows the API key
once, and only to a QA_MANAGER or an ADMIN. Rotating it replaces the hash at
once: from then on the old key gets a 401.

### Decision

- The link is kept in the `gateway_links` table, in plain
  text, because the Edge sends it to the cloud. The key of each node is still
  stored hashed.
- The Edge checks the credentials against `/iot-devices` before keeping them,
  and refuses them when the cloud does not answer.
- Signing in to the dashboard compares the credentials with the stored ones, so
  it works without internet.
- A 401 from the cloud to a request made with the stored credentials unlinks the
  Edge and ends every dashboard session. The technician links it again with the
  new key. The scheduler and `flask cloud sync` detect it. A 403 does not unlink.
- Unlinking, by hand or because of a 401, keeps the nodes, the profiles, the
  registry and the pending records.
- A new Dashboard context serves the operators. It reaches Sync and IAM only
  through its anti-corruption layers in `dashboard/integration`, which call
  their application services and translate the link and the nodes into its own
  `EdgeLink` and `Node`. It may use `shared.infrastructure`, and no context
  imports `dashboard`.
- `/api/v1/health` reports `cloud_sync.linked`. The `degraded` rule of ADR-0017
  also covers an enabled synchronization while the Edge is not linked.

### Consequences

- The database and its backups contain the key.
- The key is shared: the Edge does not know which person did each thing.
- To change the Gateway, unlink first.
- After the update, the Edge must be linked once.
- A rotated key is detected within one synchronization cycle at most. Without
  internet it is not detected, and the old key still signs in.
- If the cloud answered 401 by mistake, the Edge must be linked again. If nobody
  saved the key, it must be rotated in the cloud.
- MAJOR 2.0.0.

### Alternatives considered

- Sign in with a cloud username and password: it depends on internet, and the
  Edge does not know its laboratory before it is linked.
- Keep the settings as an alternative: two sources of truth, and an unlink would
  not last through a restart.
- Accept the rotated key at sign-in without unlinking: with the 401 detection it
  would be a second path for the same case.

## ADR-0020: Register the nodes from the dashboard

- **Status**: Accepted
- **Date**: 2026-11-29
- **Amends**: ADR-0004

### Context

Registering a node required SSH to the station to run `flask devices register`,
and a technician had to type the identifier and the type of the node by hand.
The dashboard (ADR-0019) already knows which nodes the cloud assigns to this
Edge.

### Decision

- An operator with a session registers only nodes of the cloud registry, with
  the rule of `enroll_device`: the identifier and type match, the node is
  `OPERATIONAL` and in an environment.
- The dashboard lists the nodes the cloud assigns, their type, status and
  whether they are registered or revoked in IAM, and offers *Register* only for
  the ones that can be registered.
- The key of the node is shown once, in a page sent with `Cache-Control:
  no-store`. It is never in `index.html` or in a redirect URL.
- `flask devices` stays as it was. Rotating and revoking keys stay in the CLI.
- The dashboard also unlinks the Edge, after the operator types the DEVICE ID of
  the Edge Gateway.

### Consequences

- The key of a node travels once over HTTPS to the browser of the operator.
- Registration no longer needs SSH.

### Alternatives considered

- A free form like `flask devices register`: it allows typing mistakes that the
  cloud later does not recognize.

## ADR-0021: Serve the dashboard only over HTTPS through Caddy

- **Status**: Accepted
- **Date**: 2026-11-29
- **Amends**: ADR-0010

### Context

The dashboard (ADR-0019, ADR-0020) asks for the API KEY of the Edge Gateway and
shows the API keys of the nodes, so it must not travel in clear over the LAN.
The nodes, in contrast, call the Edge over plain HTTP on port 5000 and their
firmware does not change.

### Decision

- Caddy, with `tls internal`, listens on port 443 and forwards to port 8000 of
  `qualitrack-edge`, which is not published on the station.
- Gunicorn listens without TLS on port 5000 (the nodes) and on port 8000 (Caddy).
- The dashboard answers only on `DASHBOARD_PORT`, so on port 5000 it is a 404.
- `EDGE_HOSTNAME`, the address of the station, is the name of the certificate.
- The dashboard is plain HTML without JavaScript. This departs from the HTMX
  dashboard that ADR-023 of the Nano Framework imagines: fewer parts, and no
  live updates are needed.

### Consequences

- The nodes do not change.
- Each technician installs `root.crt` of Caddy once; if the volume `caddy-data`
  is deleted, it must be installed again.
- Port 443 of the Raspberry Pi must be free.
- The API keys of the nodes still travel in clear over the LAN, as before.
- Without JavaScript, an open page does not learn that the session ended until
  the next click or reload.

### Alternatives considered

- TLS in Gunicorn: it applies to all its ports and would cut off the nodes.
- A self-signed certificate without a CA: browsers warn again at every renewal.
- Let's Encrypt: it needs a public domain.

## ADR-0022: Receive node telemetry through an MQTT broker

- **Status**: Accepted
- **Date**: 2026-12-05
- **Amends**: ADR-0010

### Context

The nodes post each reading and action to the Edge over HTTP (ADR-0018). A
node then waits for the Edge to answer, and a reading sent while the Edge
restarts is lost unless the node retries it. The course asks for a message
broker between the nodes and the Edge. The Modest IoT Nano Framework has an
MQTT client but no broker, and MQTT 3.1.1, which the ESP32 library speaks, has
no headers for the API key of a node.

### Decision

- Eclipse Mosquitto 2.0 runs on the station as the `mosquitto` service of
  `docker-compose.yml`, on port 1883, with `persistence true`.
- A node publishes to `qualitrack/nodes/{deviceId}/telemetry` with QoS 1 a flat
  JSON object: `kind` (`environment-readings`, `container-readings` or
  `actuation-event`), `api_key`, and the fields of the body of the REST route of
  that kind. `qualitrack/nodes/{deviceId}/commands` is reserved for the Edge to
  publish commands to a node later.
- The Edge subscribes with a fixed client id, `clean_session=False` and QoS 1,
  so the broker keeps the messages of its session while it is down and delivers
  them when it comes back. It acknowledges a message only after handling it
  (`manual_ack=True`): a stored or rejected message is acknowledged, while a
  failure such as a database that cannot be written leaves it unacknowledged.
- `tracking/interfaces/messaging.py` drops `kind` and `api_key`, validates the
  rest with the request models of the REST routes, requires the device of the
  topic to be the `device_id` of the body, and calls the same
  `TelemetryApplicationService`: the node is authenticated by IAM with its API
  key as over HTTP. A rejected message is logged without the key and dropped.
- `shared/infrastructure/mqtt_consumer.py` holds the Paho client; `app.py`
  composes it with the handler, so the infrastructure knows no context. It
  starts with the cloud synchronization in the single Gunicorn worker.
- The broker refuses anonymous clients. The `qualitrack-edge` account reads
  every telemetry topic and writes the command topics; the nodes share the
  `qualitrack-node` account and connect with their `DEVICE_ID` as client id, so
  the ACL lets each one write only its own telemetry topic (`%c`). The password
  file is created with `mosquitto_passwd` at deployment and kept out of Git.
- `MQTT_ENABLED` is off by default, and so is the broker of the nodes:
  `MQTT_BROKER_HOST` is empty in their `secrets.example.h`. A node gets the
  address of the broker only once `GET /api/v1/health` of its Edge shows
  `mqtt.connected: true`. HTTP stays as it is: the nodes fall back to it when
  the broker is unreachable, and they still sign in and read their
  configuration over HTTP.
- `GET /api/v1/health` and the dashboard report the connection with the broker;
  a lost connection only degrades the Edge.

### Consequences

- A node no longer waits for the Edge, and a restart of the Edge loses no
  reading: the broker holds them, up to `max_queued_messages`.
- The broker may deliver a message twice; the repositories store an observation
  once by its natural key (ADR-0008), so a repeated message changes nothing.
- The broker acknowledges a publish to the node, not the Edge. While no session
  of the Edge exists in the broker (`MQTT_ENABLED` was never on, or the
  `mosquitto-data` volume was deleted), the `mosquitto` service still runs, takes
  the messages of the nodes and discards them, and the nodes do not post them
  over HTTP. That is why a node is pointed at the broker only after the health
  of the Edge shows `mqtt.connected: true`.
- A message the Edge cannot handle stays unacknowledged in the session, and the
  broker delivers it again only on the next connection of the Edge (a restart
  of the Edge or of the broker, or a network drop), not at once. Mosquitto stops
  sending new messages to the Edge after 20 unacknowledged ones
  (`max_inflight_messages`), so a database that keeps failing shows as readings
  that stop arriving, while the health of the Edge reports the database.
- The API keys of the nodes and the broker passwords travel in clear over the
  LAN, as the API keys do over HTTP. TLS on port 8883 is future work.
- A node that knows the shared password could connect with the client id of
  another node; the API key in each message still identifies the node, so it
  cannot store telemetry as another node without that node's key.
- The station runs one more container and port 1883 must be free.
- Changing `MQTT_TOPIC_PREFIX` needs the same prefix in `mosquitto/acl`.

### Alternatives considered

- HTTP only: simpler, but a node blocks on the Edge and nothing holds a reading
  while the Edge restarts.
- One broker account per node: stronger, but one more secret to create and
  rotate per node; the API key already identifies the node.
- The API key as the MQTT password of the node: Mosquitto would need a plugin
  to check it against the IAM of the Edge.
- The `MqttGatewayClient` of the Nano Framework on the nodes: it connects
  without a user or password, so it cannot reach a broker that refuses
  anonymous clients (see the firmware repositories).
- A broker in the cloud: the readings would depend on the internet, which the
  Edge exists to avoid.
