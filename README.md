# QualiTrack Edge Service

`qualitrack-edge-service` is the Edge Application of QualiTrack. It runs on the
local station of each pharmaceutical facility (a Raspberry Pi 4) and sits
between the ESP32 nodes and the QualiTrack Cloud REST API. It follows a
Domain-Driven Design (DDD) approach.

The QualiTrack nodes are:

- the **environmental device** (`ENVIRONMENTAL_DEVICE`), which monitors the air
  quality, luminosity and motion of an environment;
- the **container monitor** (`CONTAINER_MONITOR`), which monitors the
  temperature, humidity, luminosity and RFID access of a container and acts
  on its fan and servo.

## Current Scope

- **Implemented**
  - sign-in of the environmental device and the container monitor with their
    `device_id` and `X-API-Key` (or `Authorization: Bearer`) at `POST /api/v1/auth/sign-in` (TS53, TS54)
  - `flask devices` commands to register the nodes with a random API key,
    rotate their key, revoke them and list them
  - API keys stored as SHA-256 verifiers; a key stored before with PBKDF2
    keeps working until it is rotated (ADR-0016)
  - optional registration of a development test node
  - enrollment of a node the cloud assigns to this Edge at
    `POST /api/v1/devices/enroll`, in development only
  - connection with the QualiTrack Cloud REST API as an Edge Gateway, with
    its identifier and its API key in the `X-API-Key` header
  - local copy of the cloud registry of the nodes the cloud assigns to this
    Edge Gateway (environment and cloud identifiers of each node), refreshed
    by a background thread and by `flask cloud sync`
  - reception of the air quality, luminosity and motion of the environmental device
    (TS55), of the temperature, humidity, luminosity and RFID tags of the
    container monitor (TS56), and of the actions of the container monitor
    (TS57), validated with the rules of the cloud
  - local storage of every reading and action as `PENDING` until the cloud
    accepts it (TS60); a retry of the same observation is not stored twice
  - synchronization of the pending readings of the environmental device (TS61)
    and the container monitors (TS62) and of the actions (TS63) with the
    cloud, oldest first, by the background thread and by `flask cloud sync`
  - local copy of the environmental profile of each node, read from the cloud
    (TS64), and its delivery to the environmental device (TS58) and the
    container monitor (TS59) at `GET /api/v1/configurations/{deviceId}`
  - SQLite persistence through Peewee
  - deployment on the local station with Docker Compose and Gunicorn, with the
    database in the `qualitrack-data` volume (report 4.1.3.4)
  - health of the Edge at `GET /api/v1/health`, which Docker checks every 30
    seconds (ADR-0017)
  - a dashboard at `/dashboard/` to link the Edge with its Edge Gateway, sign
    in with the credentials of the Gateway and see the status of the Edge
    (ADR-0019)
  - optional reception of the readings and actions the nodes publish to the
    Eclipse Mosquitto broker of the station, with a persistent session that
    keeps them while the Edge is down; HTTP keeps working as the fallback of
    the nodes (ADR-0022)

These cover the Edge stories of the QualiTrack Report (epic EP07, TS53–TS64).

## Bounded Contexts

### IAM (Identity and Access Management)

Identifies the ESP32 nodes and validates their credentials.

- **Core concept**: `Device`
- **Device identity**: `device_id` is the identifier with which the cloud
  registers the node for the Edge (`sensorExternalId`, for example `ENV-001`).

### Tracking

Receives the telemetry and actions of the nodes, keeps them until the cloud
accepts them, and hands each node the configuration it applies. It is the Edge
counterpart of the Tracking & Telemetry bounded context of the cloud platform.

- **Core concepts**: `TelemetryReading` (one metric a node measured at a
  moment) and `ActuationEvent` (an action of a container monitor), each with
  its synchronization status; `EnvironmentalProfile`, the thresholds and
  actuation rules a node applies, with the version of the cloud.
- **Anti-corruption layer**: `IamAntiCorruptionLayer` translates IAM's
  authentication into Tracking's own `ReportingDevice`, so Tracking does not
  depend on IAM's model.
- **Interfaces**: the REST routes (`interfaces/services.py`) and the MQTT
  messages of the nodes (`interfaces/messaging.py`) validate with the same
  request models and call the same application service (ADR-0022).

### Dashboard

Serves the plain HTML pages with which a technician links the Edge with its
Edge Gateway, signs in, registers the nodes and unlinks the Edge (ADR-0019,
ADR-0020).

- **Core concepts**: `OperatorSession`, an operator signed in with the
  credentials of the Gateway; `EdgeLink`, `Node` and `EdgeStatus`, what the
  status page shows of the link and the nodes.
- **Anti-corruption layers**: its `SyncAntiCorruptionLayer` links and unlinks
  the Edge and lists and registers the nodes through Sync's application
  services, and its `IamAntiCorruptionLayer` reports the nodes registered in
  this Edge. Nothing else of the dashboard imports another context.
- **Services**: `DashboardAccessService` signs operators in and unlinks the
  Edge; `EdgeAdministrationService` builds the status page and registers the
  nodes; `LoginThrottle` limits the failed attempts.

### Sync

Exchanges data with the cloud: it reads the device registry and the profiles
and sends the readings and actions Tracking keeps pending. It uses the model
of Tracking directly, and Tracking does not depend on it (ADR-0015).

- **Core concept**: `MonitoredDevice`, a node of this Edge as the cloud
  registers it, with the cloud identifiers its telemetry is synchronized to.
- **Anti-corruption layer**: its own `IamAntiCorruptionLayer` reports the nodes
  registered in this Edge.
- **Cloud gateways**: `CloudDeviceRegistryGateway` reads the equipment of the
  laboratory, `CloudProfileGateway` the profile of each node and
  `CloudTelemetryGateway` sends the pending readings and actions. Each one
  translates the resources of the cloud into Edge concepts.
- **Commands**: `flask cloud sync`, `pending`, `devices` and `profiles`.
- **Enrollment**: `POST /api/v1/devices/enroll` gives a node the cached cloud
  registry authorizes its local API key (development only).

### Shared

Infrastructure shared by the bounded contexts: the SQLite database, the
authenticated session with the cloud, the background synchronization thread
and the MQTT client that receives the telemetry of the nodes from the broker
(ADR-0022). Its interfaces layer reports the health of the Edge at
`GET /api/v1/health` (ADR-0017).

## Layered Architecture

Each bounded context follows the same structure:

- **Domain**: entities, value objects, repository contracts and business rules,
  without framework or ORM concerns.
- **Application**: use cases that coordinate repositories and domain objects.
- **Integration**: the anti-corruption layer a context uses to reach another
  one.
- **Infrastructure**: Peewee models, repository implementations and cloud
  gateways.
- **Interfaces**: Flask HTTP endpoints with request validation in Pydantic, and
  Flask commands.

```text
qualitrack-edge-service/
├── app.py               # application factory and composition
├── config.py            # environment settings
├── wsgi.py              # entry point of Gunicorn
├── gunicorn.conf.py
├── Dockerfile
├── docker-compose.yml   # service qualitrack-edge and volume qualitrack-data
├── iam/
│   ├── domain/
│   ├── application/
│   ├── infrastructure/
│   └── interfaces/
├── tracking/
│   ├── domain/
│   ├── application/
│   ├── integration/
│   ├── infrastructure/
│   └── interfaces/
├── sync/
│   ├── domain/
│   ├── application/
│   ├── integration/
│   ├── infrastructure/
│   └── interfaces/
├── shared/
│   ├── infrastructure/
│   └── interfaces/      # GET /api/v1/health
├── docs/                # technical stories, class diagram, ADRs
└── tests/
```

## Technical Stories

The technical stories are the Edge stories of the QualiTrack Report (epic
EP07). They describe the contract of the Edge with the nodes and the cloud from
the perspective of the developer who integrates them, for unattended
node-to-Edge and Edge-to-cloud interactions.

- Source of truth: [`docs/user-stories.md`](docs/user-stories.md)
- Story style: `As a ... I want to ... so that ...` with Gherkin acceptance
  criteria (`Given/When/Then`) and a Requirements Traceability Matrix to the
  implementation
- Focus: observable Edge behavior (authentication, validation, local storage,
  synchronization, configuration), not user interface behavior

### Story-to-Context Mapping

- **IAM bounded context**: `TS53`, `TS54`, and the authentication of `TS55`–`TS59`
- **Tracking bounded context**: `TS55`, `TS56`, `TS57`, `TS58`, `TS59`, `TS60`
- **Sync bounded context**: `TS61`, `TS62`, `TS63`, `TS64`, and the
  `flask cloud pending` command of `TS60`
- **Shared infrastructure**: the cloud session and the background
  synchronization of `TS61`–`TS64`

## Technology Stack

- Python 3.13+
- Flask
- flask-openapi3 (OpenAPI document and its viewers)
- Peewee
- Pydantic
- python-dotenv
- Requests
- paho-mqtt (client of the MQTT broker)
- SQLite
- Gunicorn
- Eclipse Mosquitto 2.0 (MQTT broker of the station)
- Docker Compose (Raspberry Pi 4 with Raspberry Pi OS Lite on the local station)

Exact Python dependencies are declared in [`requirements.txt`](requirements.txt).

## Getting Started

### 1. Create a virtual environment

```sh
python -m venv .venv
source .venv/bin/activate      # Windows: .venv\Scripts\activate
```

### 2. Install dependencies

```sh
pip install -r requirements.txt
```

### 3. Configure the environment

Copy [`.env.example`](.env.example) to `.env.development` and adjust the values.
`APP_ENV` selects the file (`.env.development` or `.env.production`), and
process environment variables override its values. `config.py` validates the
settings and does not supply defaults for missing ones.

| Variable | Description |
|---|---|
| `APP_ENV` | `development` or `production` |
| `DEBUG` | Flask debug mode; must be `false` in production |
| `DATABASE_PATH` | Path of the SQLite database, relative to the project root |
| `SEED_TEST_DEVICE` | Registers a development test node on startup; must be `false` in production |
| `TEST_DEVICE_ID` | Identifier of the test node, as the cloud registers it (`sensorExternalId`) |
| `TEST_DEVICE_API_KEY` | Local-only API key of the test node; required when seeding is enabled |
| `HOST` | Address the service listens on; `0.0.0.0` lets the nodes of the local network reach it |
| `PORT` | Port the service listens on |
| `DASHBOARD_PORT` | Optional, 8000 by default. Port the [dashboard](#dashboard) answers on; it must differ from `PORT` in production. `.env.example` sets it to `5000` for development, so `python app.py` serves everything; there the session cookie is `Secure` only over HTTPS, so the dashboard also works over plain HTTP |
| `CLOUD_SYNC_ENABLED` | Connects the Edge with the QualiTrack Cloud REST API |
| `CLOUD_API_URL` | Base URL of the cloud, without `/api/v1`; it must use `https` in production |
| `CLOUD_SYNC_INTERVAL_SECONDS` | Seconds between two synchronizations of the background thread |
| `SYNCED_RETENTION_DAYS` | Optional, 7 by default. Days the Edge keeps a reading or action after the cloud accepted it; then it deletes it |
| `REJECTED_RETENTION_DAYS` | Optional, 90 by default. Days the Edge keeps a reading or action the cloud refused for good; then it deletes it |
| `MQTT_ENABLED` | Optional, `false` by default. Receives the telemetry the nodes publish to the MQTT broker (ADR-0022) |
| `MQTT_HOST` | Host of the broker; `docker-compose.yml` sets it to `mosquitto` |
| `MQTT_PORT` | Optional, 1883 by default. Port of the broker |
| `MQTT_USERNAME` | Account of the Edge in the broker, `qualitrack-edge` |
| `MQTT_PASSWORD` | Password of that account; keep it out of version control |
| `MQTT_CLIENT_ID` | Optional, `qualitrack-edge` by default. Fixed client id, which keeps the session of the Edge in the broker |
| `MQTT_TOPIC_PREFIX` | Optional, `qualitrack` by default. First level of the topics; `mosquitto/acl` must use the same one |

The cloud settings other than `CLOUD_SYNC_ENABLED` are required only when the
synchronization is enabled, and `MQTT_HOST`, `MQTT_USERNAME` and
`MQTT_PASSWORD` only when `MQTT_ENABLED` is `true`.

While the synchronization is enabled, the background thread also deletes the
old `SYNCED` and `REJECTED` readings and actions (at most once an hour, in
short batches). Pending records are never deleted, so the database still grows
if the cloud cannot take them; `flask --app app cloud pending` shows how many
there are.

### 4. Connect the Edge with the cloud

The Edge authenticates in the cloud as an Edge Gateway (ADR-0014). In
QualiTrack, register the Edge Gateway, place it in the environment it serves
and generate its API key, which the cloud shows only once. The credentials of
the Gateway are not settings (ADR-0019): set `CLOUD_SYNC_ENABLED=true` with the
other `CLOUD_*` settings, start the service, open the [dashboard](#dashboard)
and link the Edge with the DEVICE ID of the Gateway and its API KEY. The Edge
checks them against the cloud before it keeps them, and keeps nothing when the
cloud refuses them or cannot be reached. Until it is linked, the Edge keeps
serving the nodes and stores their readings and actions as `PENDING`, and
`GET /api/v1/health` reports `degraded` with `cloud_sync.linked` set to
`false`. Once it is linked, check the connection:

```sh
flask --app app cloud sync
flask --app app cloud devices
flask --app app cloud profiles
```

If the station loses the key or it is exposed, regenerate it in the detail of
the Edge Gateway (platform 2.2.0): the previous key stops working at once. The
cloud answers `401` to it, so within one synchronization cycle the Edge unlinks
itself and closes every dashboard session; then link it again with the new
API KEY at `/dashboard/sign-in`. Unlinking keeps the nodes, the profiles, the
registry copy and the pending records. A Gateway that is in maintenance, out of
service, inactive or not placed in an environment cannot connect: the cloud
answers `403` with the reason, which the synchronization logs. A `403` does not
unlink the Edge.

`cloud sync` runs now what the background thread runs every
`CLOUD_SYNC_INTERVAL_SECONDS` while the service is up:

1. It reads the IoT devices the cloud assigns to this Edge Gateway
   (`/edge-gateways/{deviceId}/iot-devices`): environmental devices and
   container monitors of the environment of the Gateway, 15 at most. When the
   environment has more devices, the cloud distributes them among its
   Gateways, so the Edge neither chooses nor filters environments. `cloud
   devices` lists this local copy with the environment and cloud identifier of
   each node, and `cloud sync` names the nodes registered in this Edge that the
   cloud does not assign to it, for example because of a different
   `sensorExternalId`.
2. It copies the environmental profile of every node placed in an
   environment (`/edge-gateways/{deviceId}/iot-devices/{id}/environmental-profile`):
   the profile of the environment for the environmental device, and the
   profile of the container monitor for a container monitor. A node without a
   profile in the cloud has none in the Edge. The copy changes only when every
   profile was read, so the nodes keep the last one while the cloud is
   unreachable. `cloud profiles` lists it.
3. It sends the pending readings and actions, oldest first and four at a
   time, to the cloud route of their node (`/edge-gateways/{deviceId}/iot-devices/{id}/telemetry-measurements`,
   and `.../actuation-events` for the actions of a container monitor).
   - `201` or `200` (the cloud already had it): the record becomes `SYNCED`.
   - `400`, `404`, `409` or `422`: the cloud refuses it for good, so it becomes
     `REJECTED` and the reason is logged.
   - A node the registry does not place in an environment yet: its records
     stay `PENDING` until it is; they are counted, not read.
   - Cloud not reachable, a server error, a rejected API key or a Gateway
     the cloud does not let connect: the
     synchronization stops once the four records in flight are answered, the
     records keep their state and the next cycle retries them. A rejected API
     key also unlinks the Edge, so the next cycles wait until it is linked
     again.
4. It deletes the records that became `SYNCED` more than
   `SYNCED_RETENTION_DAYS` ago and the `REJECTED` ones older than
   `REJECTED_RETENTION_DAYS`, counted from the moment the Edge received them.

### 5. Register the nodes

Register each ESP32 with the identifier the cloud registers for it
(`sensorExternalId`) and its type. The command generates a random API key and
shows it only once: write it to the firmware of the node. The Edge keeps only
its one-way verifier.

```sh
flask --app app devices register ENV-001 ENVIRONMENTAL_DEVICE
flask --app app devices register CNT-001 CONTAINER_MONITOR
flask --app app devices list
```

`flask --app app devices rotate-key <device_id>` gives a node a new key and
invalidates the previous one. `flask --app app devices revoke <device_id>`
stops a node from signing in. These operations are not exposed over HTTP.

Instead of the command, a technician can register the nodes in the dashboard
(see "Dashboard"): it lists the nodes the cloud assigns to this Edge, offers
*Register* for those that are operational and in an environment, and shows
the API key of the node once. Write it to the firmware right away; the page
is not shown again.

In development, a node the cloud assigns to this Edge can also obtain its key
itself with `POST /api/v1/devices/enroll` (see the API contract).

### 6. Run the service

```sh
APP_ENV=development python app.py
```

`python app.py` also starts the background synchronization with the cloud;
`flask` commands never start it. The built-in Flask server is for development
only; the local station runs Gunicorn (see [Deployment](#deployment-on-the-local-station)).

`flask --app app cloud pending` counts the stored readings and actions by
synchronization status (`PENDING`, `SYNCED`, `REJECTED`).

### 7. Run the tests

```sh
python -m unittest -v
```

## Deployment on the Local Station

The Edge runs on the local station of the facility, a Raspberry Pi 4 with
Raspberry Pi OS Lite and Docker Engine (report 4.1.3.4). Docker Compose runs
the service `qualitrack-edge`: the Edge REST API on Gunicorn with one worker
process, as SQLite and the synchronization thread expect, which also starts the
background synchronization with the cloud. The named volume `qualitrack-data`
keeps the SQLite database, so the readings survive a restart or the recreation
of the container. The service `caddy` serves the dashboard over HTTPS on port
`443` and forwards it to port `8000` of the Edge, which is not published
(ADR-0021). The service `mosquitto` is the MQTT broker of the station on port
`1883`: the nodes publish their readings and actions to it and the Edge
subscribes, and the volume `mosquitto-data` keeps the messages of the Edge
while it is down (ADR-0022). The containers restart with the station.

### 1. Configure the station

```sh
cp .env.example .env.production
```

In `.env.production`, set `TEST_DEVICE_ID` (required by the settings even
without the test node), `EDGE_HOSTNAME` (the address of the station that the
technicians type in the browser, for example `192.168.1.50`) and
`CLOUD_SYNC_ENABLED` and `CLOUD_API_URL`, with an `https` URL, and
`MQTT_ENABLED=true` and `MQTT_PASSWORD`, the password of the `qualitrack-edge`
account of the broker (step 2). The Edge Gateway credentials are not settings:
the technician links the Gateway from the dashboard after the first start
(step 4). `docker-compose.yml` fixes the
production values: `APP_ENV`, `DEBUG=false`, `SEED_TEST_DEVICE=false`,
`DATABASE_PATH=/data/edge.db`, `HOST`, `PORT`, `DASHBOARD_PORT=8000` and
`MQTT_HOST=mosquitto`. Keep `.env.production` out of version control.

### 2. Create the accounts of the MQTT broker

The broker refuses anonymous clients. Create its password file once, before the
first start, with the `mosquitto_passwd` of the same image; each command asks
for the password twice, so it never stays in the shell history:

```sh
docker run --rm -it -v "$PWD/mosquitto:/work" eclipse-mosquitto:2.0.23 mosquitto_passwd -c /work/passwd qualitrack-edge
docker run --rm -it -v "$PWD/mosquitto:/work" eclipse-mosquitto:2.0.23 mosquitto_passwd /work/passwd qualitrack-node
docker run --rm -v "$PWD/mosquitto:/work" eclipse-mosquitto:2.0.23 sh -c 'chown 1883:1883 /work/passwd && chmod 0600 /work/passwd'
```

`-c` creates the file: use it only for the first account. The password of
`qualitrack-edge` goes in `MQTT_PASSWORD` of `.env.production`; the password of
`qualitrack-node` goes in `MQTT_PASSWORD` of the `secrets.h` of every node,
which connects with its `DEVICE_ID` as client id.

Point the nodes at the broker (`MQTT_BROKER_HOST` in their `secrets.h`) only
after `GET /api/v1/health` shows `"mqtt": {"enabled": true, "connected": true}`.
The broker acknowledges each message to the node, not the Edge: before the Edge
has subscribed once with `MQTT_ENABLED=true`, it has no session to keep them in,
so it discards them and the node does not post them over HTTP. The `mosquitto`
service starts with `docker compose up` even while `MQTT_ENABLED` is `false`. `mosquitto/passwd` holds only
hashes and is ignored by Git. [`mosquitto/acl`](mosquitto/acl) lets the Edge read
every telemetry topic and each node write only its own. After changing a
password, run `docker compose restart mosquitto`. Mosquitto 2.0 warns at start
that the read-only `acl` belongs to another user and is world readable; it holds
no secret, and the warning does not stop the broker.

### 3. Start the service

```sh
docker compose up -d --build
docker compose logs -f qualitrack-edge
```

The Edge listens on port `5000` of the station; the nodes use
`http://<station address>:5000/api/v1`, over plain HTTP as always. Port `443`
of the station must be free for Caddy and port `1883` for the broker. Docker checks
`GET /api/v1/health` every 30 seconds: `docker compose ps` shows the container
as `healthy`, or `unhealthy` when the database cannot be read. Docker does not
restart an unhealthy container by itself; check `docker compose logs`.

### 4. Trust the certificate and link the Gateway

Caddy signs the certificate of `EDGE_HOSTNAME` with its own local CA. Export the
root of that CA once and install it in the browser of each technician:

```sh
docker compose cp caddy:/data/caddy/pki/authorities/local/root.crt ./qualitrack-edge-root.crt
```

If the volume `caddy-data` is deleted, Caddy creates a new CA and the root must
be installed again. Then open `https://<EDGE_HOSTNAME>/dashboard/` and link the
Edge Gateway at `https://<EDGE_HOSTNAME>/dashboard/sign-in`, with its DEVICE ID
and API KEY (see Dashboard).

### 5. Register the nodes and check the cloud

The nodes can be registered from the dashboard, or with the `flask` commands,
which run inside the container:

```sh
docker compose exec qualitrack-edge flask --app app devices register ENV-001 ENVIRONMENTAL_DEVICE
docker compose exec qualitrack-edge flask --app app devices register CNT-001 CONTAINER_MONITOR
docker compose exec qualitrack-edge flask --app app cloud sync
docker compose exec qualitrack-edge flask --app app cloud pending
```

### 6. Watch the broker

`mosquitto_sub` in the broker container shows every message the nodes publish,
and `mosquitto_pub` publishes one as a node would (replace the passwords and the
API key, and keep them out of shared terminals):

```sh
docker compose exec mosquitto mosquitto_sub -u qualitrack-edge -P '<edge password>' -t 'qualitrack/nodes/+/telemetry' -v
docker compose exec mosquitto mosquitto_pub -u qualitrack-node -P '<node password>' -i ENV-001 -q 1 \
  -t qualitrack/nodes/ENV-001/telemetry \
  -m '{"kind":"environment-readings","api_key":"<api key of ENV-001>","device_id":"ENV-001","measured_at":"2026-12-05T10:00:00-05:00","air_quality":412.5}'
docker compose exec qualitrack-edge flask --app app cloud pending
```

`mosquitto_sub` with the account of the Edge does not take its session, as long
as it uses its own client id (the default one is random); the account may only
read the telemetry topics, so subscribe to exactly that filter. The Edge logs each
rejected message with its reason, never with its API key:
`docker compose logs qualitrack-edge | grep MQTT`. To see that the broker keeps
the readings while the Edge is down, run `docker compose stop qualitrack-edge`
while the nodes publish, then `docker compose start qualitrack-edge`: the
readings of that time arrive and `flask --app app cloud pending` counts them.

### 7. Update the service

```sh
git pull
docker compose up -d --build
```

To update from 1.1.1, set `EDGE_HOSTNAME` in `.env.production` before
`docker compose up -d --build`. `CLOUD_DEVICE_ID` and `CLOUD_API_KEY` are no
longer read. Copy their values before removing them: they are the DEVICE ID and
the API KEY that the technician types in the dashboard, and the cloud shows the
key only once. After the update, link the Edge once from the dashboard
(step 4); until then it keeps serving the nodes and stores their telemetry as
`PENDING`.

`docker compose down` stops the service and keeps the volume; only
`docker compose down -v` deletes the database. The CI builds the image for
`linux/arm64`, the architecture of the Raspberry Pi 4, and runs the compose
file to check the service, its health check, the commands, the volume and the
broker, also while the Edge is stopped.

To update from 2.0.0 and receive the telemetry through the broker, create the
accounts of the broker (step 2) and set `MQTT_ENABLED=true` and
`MQTT_PASSWORD` before `docker compose up -d --build`. Without them, the
`mosquitto` service cannot start and the Edge keeps receiving over HTTP only.

## Dashboard

The dashboard (`/dashboard/`) is a few plain HTML pages, without JavaScript,
for the technicians of the station (ADR-0019). It answers only on
`DASHBOARD_PORT`; on any other port `/dashboard/` answers `404`. Its session
cookie is `Secure`, so the browser must reach it over HTTPS or on `localhost`.

- **Link this Edge**: while the Edge is not linked, the sign-in page asks for
  the DEVICE ID of the Edge Gateway and its API KEY. The Edge checks them
  against the cloud before it keeps them, so linking needs internet.
- **Sign in**: once the Edge is linked, the same page signs in with the same
  DEVICE ID and API KEY. The Edge compares them with the stored ones, so
  signing in works without internet. After five failed attempts within a
  minute, it refuses every attempt until that minute has passed.
- **Status**: the DEVICE ID of the Gateway, when the Edge was linked, the
  health of the Edge, the time of the last synchronization cycle and
  *Sign out*.
- **Nodes**: the nodes the cloud assigns to this Edge, with their type, status
  and whether they are registered or revoked in the Edge. *Register* appears
  only for the operational nodes that are in an environment, and shows the API
  key of the node once (ADR-0020). A line lists the nodes registered in the Edge
  that the cloud no longer assigns to it. Rotating and revoking keys stay in
  `flask devices`.
- **Unlink**: type the DEVICE ID of the Gateway to unlink the Edge and close
  every session. The nodes, profiles and pending records are kept.
- With `CLOUD_SYNC_ENABLED=false`, the dashboard only says that the
  synchronization is disabled.

The pages never show the API KEY back. A session ends after 30 idle minutes,
after 8 hours, at *Sign out* or when the service restarts.

When the API KEY is regenerated in the cloud, the cloud answers `401` to the old
one: within one synchronization cycle the Edge unlinks itself, closes every
session, and the sign-in page says when the cloud rejected the key. Link the
Edge again with the new API KEY. Until then it keeps serving the nodes and
storing their records as `PENDING`. A `403` does not unlink the Edge.

In development, open `http://localhost:5000/dashboard/`: `.env.example` sets
`DASHBOARD_PORT` to the same port as `PORT`. Browsers keep `Secure` cookies on
`localhost`, but not over HTTP to an IP address, so the sign-in does not stick
at `http://<IP>:5000/dashboard/`. Linking or signing in over plain
`http://<IP>:5000/dashboard/` also sends the API KEY of the Gateway in clear
over the LAN, so use it only for development.

## API Contract

With the service running, the OpenAPI document of these routes is served at
`/openapi/openapi.json`, and `/openapi/` lists its viewers: Swagger UI
(`/openapi/swagger`), ReDoc, RapiDoc, RapiPDF, Scalar and Elements.

### Check the health of the Edge

`GET /api/v1/health`

Needs no API key, so Docker and a technician of the local network can call
it; it shows no identifiers, keys or error messages (ADR-0017). The Edge is
`ok` while its database answers. While the synchronization is enabled, an
Edge that is not linked to its Edge Gateway, or a synchronization that failed
in its last cycle, stopped, or ended no cycle in three intervals, makes it
`degraded`, while the nodes are still served and their records stay
`PENDING`. While `MQTT_ENABLED` is `true`, an Edge that is not connected to the
broker is `degraded` too: the nodes then send their telemetry over HTTP.

| Response | When |
|---|---|
| `200 OK` | `status` is `ok` or `degraded` |
| `503 Service Unavailable` | `status` is `unavailable`: the database cannot be read |

```json
{
  "status": "degraded",
  "database": "ok",
  "cloud_sync": {
    "enabled": true,
    "running": true,
    "last_cycle_at": "2026-11-14T04:00:00Z",
    "failed_tasks": ["pending telemetry"],
    "behind": false,
    "linked": true
  },
  "mqtt": {
    "enabled": true,
    "connected": true,
    "last_connected_at": "2026-11-14T03:58:12Z"
  }
}
```

`failed_tasks` names the tasks of the last cycle that failed: `device
registry`, `environmental profiles`, `pending telemetry` or `telemetry purge`;
`docker compose logs` has the reason. `linked` is `false` while the Edge holds
no Edge Gateway credentials: before a technician links it in the dashboard, and
after the cloud rejects its API KEY. While `CLOUD_SYNC_ENABLED` is `false`,
`cloud_sync` is `{"enabled": false}`, and while `MQTT_ENABLED` is `false`,
`mqtt` is `{"enabled": false}`. `last_connected_at` is the last time the broker
accepted the Edge. `flask --app app cloud pending` counts the pending records,
which the check leaves out so that it stays cheap.

### Sign in a node

`POST /api/v1/auth/sign-in`

Checks that the environmental device or container monitor is registered,
active, and presents its matching API key (TS53, TS54).

#### Required headers

- `Content-Type: application/json`
- `X-API-Key: <node api key>`, or `Authorization: Bearer <node api key>` (ADR-0018)

#### Request body

```json
{
  "device_id": "ENV-001"
}
```

#### Responses

- `200 OK`: credentials are valid.
- `400 Bad Request`: invalid JSON, an empty `device_id` or unexpected fields.
- `401 Unauthorized`: missing or invalid API key, or unknown or revoked node.
- `415 Unsupported Media Type`: the request is not JSON.

#### Success response

```json
{
  "device_id": "ENV-001",
  "device_type": "ENVIRONMENTAL_DEVICE",
  "authenticated": true
}
```

### Enroll a node (development only)

`POST /api/v1/devices/enroll`

Gives a node its local API key without the `flask devices register` command.
The Edge accepts the node when the local copy of the cloud registry has it
with the same type, placed in an environment and `OPERATIONAL`, and the node
is not registered in the Edge yet. The node does not prove its identity, so
the route answers `403` unless `APP_ENV` is `development`.

Header: `Content-Type: application/json`.

```json
{
  "device_id": "ENV-001",
  "device_type": "ENVIRONMENTAL_DEVICE"
}
```

| Response | When |
|---|---|
| `201 Created` | the node is registered; the API key is shown only this once |
| `400 Bad Request` | invalid JSON, an empty `device_id`, an unknown type or unexpected fields |
| `403 Forbidden` | the Edge is not in development, or the cloud registry does not authorize the node |
| `409 Conflict` | the node is already registered in the Edge |
| `415 Unsupported Media Type` | the request is not JSON |

```json
{
  "device_id": "ENV-001",
  "device_type": "ENVIRONMENTAL_DEVICE",
  "api_key": "<api key>"
}
```

### Send readings and actions

The three endpoints below share these rules:

- Headers: `Content-Type: application/json` and `X-API-Key: <node api key>`
  (or `Authorization: Bearer <node api key>`, ADR-0018); the body carries the
  `device_id` of the node.
- Times are ISO 8601 with an offset, supplied by the node and normalized to
  UTC. They cannot be more than 5 minutes in the future, as in the cloud.
- `profile_version` (optional) is the version of the environmental profile the
  node applied.
- A node, metric and measurement time identify a reading, and a node, action
  and time identify an action, as in the cloud. Sending the same observation
  again returns the stored one with `200 OK` instead of storing it twice;
  sending it with different data returns `409 Conflict` and stores nothing of
  that request.
- Every stored reading and action starts as `PENDING` until the cloud accepts
  it.

| Response | When |
|---|---|
| `201 Created` | something new was stored |
| `200 OK` | identical retry |
| `400 Bad Request` | invalid JSON, unknown fields, a missing or naive time, a future time, a non-finite value, motion other than `true`/`false`, a `luminosity` of the environmental device that is not a JSON number of 0 or more, a tag longer than 120 characters, an incomplete cause, or no metric at all |
| `401 Unauthorized` | missing `device_id`, missing or invalid API key, unknown or revoked node |
| `403 Forbidden` | the node type does not send that telemetry |
| `409 Conflict` | the observation was already sent with different data |
| `415 Unsupported Media Type` | the request is not JSON |

#### Environmental device readings (TS55)

`POST /api/v1/monitoring/environment-readings`

```json
{
  "device_id": "ENV-001",
  "measured_at": "2026-11-03T10:15:00-05:00",
  "profile_version": 3,
  "air_quality": 412.5,
  "luminosity": 300.0,
  "motion": true
}
```

`air_quality` is in ppm, `luminosity` is the light of the room in lux and
`motion` is `true` when motion is detected and `false` when the zone is quiet
again. Each one is optional, but a reading needs at least one. The luminosity
is the only metric both node types report.

```json
{
  "device_id": "ENV-001",
  "measured_at": "2026-11-03T15:15:00Z",
  "profile_version": 3,
  "readings": [
    {"id": 1, "metric": "AIR_QUALITY", "value": 412.5, "text_value": null, "sync_status": "PENDING"},
    {"id": 2, "metric": "LUMINOSITY", "value": 300.0, "text_value": null, "sync_status": "PENDING"},
    {"id": 3, "metric": "MOTION", "value": 1.0, "text_value": null, "sync_status": "PENDING"}
  ]
}
```

#### Container monitor readings (TS56)

`POST /api/v1/monitoring/container-readings`

```json
{
  "device_id": "CNT-001",
  "measured_at": "2026-11-03T10:15:00-05:00",
  "profile_version": 3,
  "temperature": 21.5,
  "humidity": 48,
  "luminosity": 120,
  "rfid_tag": "E200-3412-0001"
}
```

`temperature` is in °C, `humidity` in %, `luminosity` in lux and `rfid_tag` is
the tag read on the container. Each one is optional, but a reading needs at
least one. The response has the same shape as the environmental one.

#### Container monitor actions (TS57)

`POST /api/v1/control/actuation-events`

```json
{
  "device_id": "CNT-001",
  "action": "VENTILATION_ON",
  "trigger_metric": "TEMPERATURE",
  "trigger_state": "WARNING",
  "result": "EXECUTED",
  "occurred_at": "2026-11-03T10:15:05-05:00",
  "profile_version": 3
}
```

- `action`: `VENTILATION_ON`, `VENTILATION_OFF`, `COOLING_ON`, `COOLING_OFF`,
  `SERVO_OPEN` or `SERVO_CLOSE`.
- `trigger_metric` and `trigger_state` (optional, together): the metric with
  thresholds (`TEMPERATURE`, `HUMIDITY` or `LUMINOSITY`) and the state
  (`WARNING`, `CRITICAL` or `NORMAL`) that caused the action. An action opened
  by an RFID tag has no cause.
- `result` (optional): `EXECUTED` (default) or `FAILED`.

The response is the stored action with its `id` and `sync_status`.

### Publish readings and actions through the MQTT broker

With `MQTT_ENABLED`, the nodes can publish the same readings and actions to the
broker instead of posting them (ADR-0022). They still sign in and read their
configuration over HTTP, and post over HTTP when the broker is unreachable.

| Topic | Publisher | Subscriber | QoS |
|---|---|---|---|
| `qualitrack/nodes/{deviceId}/telemetry` | the node | the Edge | 1 |
| `qualitrack/nodes/{deviceId}/commands` | the Edge (reserved, not used yet) | the node | 1 |

The node connects as `qualitrack-node` with its `DEVICE_ID` as client id. The
payload is one flat JSON object of up to 512 bytes:

```json
{
  "kind": "environment-readings",
  "api_key": "<node api key>",
  "device_id": "ENV-001",
  "measured_at": "2026-12-05T10:00:00-05:00",
  "profile_version": 3,
  "air_quality": 412.5,
  "luminosity": 230.0,
  "motion": false
}
```

- `kind` is `environment-readings`, `container-readings` or `actuation-event`
  and selects the body of `POST /api/v1/monitoring/environment-readings`,
  `POST /api/v1/monitoring/container-readings` or
  `POST /api/v1/control/actuation-events`.
- `api_key` is the API key of the node, since MQTT 3.1.1 has no headers.
- The other fields are exactly the body of that route, with the same rules.
- The `deviceId` of the topic must be the `device_id` of the body.

The broker acknowledges a message once it holds it, so the node gets no answer
from the Edge. The Edge stores a valid message as `PENDING`, ignores a message
it already stored, and logs and drops any other: a wrong API key, an unknown
`kind`, invalid fields, a device that is not the one of the topic, or an
observation sent before with different data.

### Read the configuration of a node (TS58, TS59)

`GET /api/v1/configurations/{deviceId}`

Header: `X-API-Key: <node api key>` (or `Authorization: Bearer <node api key>`). The node reads its own configuration: the
profile of its environment for the environmental device, or its own profile
for a container monitor, as the Edge last copied it from the cloud. The node
applies the thresholds and rules and sends `profile_version` back with its
readings and actions.

| Response | When |
|---|---|
| `200 OK` | the configuration of the node |
| `401 Unauthorized` | missing or invalid API key, or unknown or revoked node |
| `404 Not Found` | the Edge has no profile of the cloud for the node yet |

```json
{
  "device_id": "CNT-001",
  "device_type": "CONTAINER_MONITOR",
  "profile_version": 3,
  "thresholds": [
    {"metric": "TEMPERATURE", "unit": "°C", "normal_min": 15.0, "normal_max": 25.0,
     "critical_min": 8.0, "critical_max": 30.0}
  ],
  "actuation_rules": [
    {"metric": "TEMPERATURE", "state": "WARNING", "action": "VENTILATION_ON"}
  ],
  "updated_at": "2026-11-03T14:00:00Z",
  "synced_at": "2026-11-03T15:00:00Z"
}
```

A value inside `normal_min`..`normal_max` is `NORMAL`, outside it but inside
`critical_min`..`critical_max` is `WARNING`, and beyond it is `CRITICAL`; a
`null` side has no limit. `updated_at` is the last change in the cloud and
`synced_at` when the Edge copied it.

## Documentation

Additional documentation is available in [`docs/`](docs):

- [`docs/user-stories.md`](docs/user-stories.md): technical stories TS53–TS64
  with their acceptance criteria and the Requirements Traceability Matrix.
- [`docs/class-diagram.puml`](docs/class-diagram.puml): PlantUML diagram of the
  bounded contexts, their layers and relationships, and the composition of the
  application.
- [`docs/adrs.md`](docs/adrs.md): architecture decisions and their
  consequences.

## Changelog

Project history is tracked in [`CHANGELOG.md`](CHANGELOG.md) using the Keep a
Changelog format.

## License

This project is licensed under the QualiTrack Proprietary Software License. See
[`LICENSE.md`](LICENSE.md) for details.
