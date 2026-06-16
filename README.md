# PodNet - Personal Rapid Transit (PRT) Simulation

This is a traffic simulation of a fleet of autonomous pods (small self-driving vehicles) operating across rail network in the city of Oshawa, Ontario. The pods pick passengers up from station stops, drive them to their destination, and then circulate on their own until their next assigned trip. The simulation runs in real time using **SUMO** (a traffic simulator) and is controlled by a Python dispatcher that you interact with directly through the **CLI** or the **Android Mobile App**.

---

## What Does It Do?

- **30 autonomous pods** spawn on the road network and begin circulating (driving around) while they wait for trip requests.
- You submit a ride request with a **pickup stop** and a **drop-off stop**.
- The dispatcher finds the closest available pod, routes it to the pickup, then to the destination.
- You can also dispatch a **platoon** — a convoy of multiple pods travelling together to the same stop (useful for group trips or high demand scenarios).
- **Road blockages** can be simulated to test how the pods reroute around obstacles.
- At the end of the session, a **KPI report** is written to `output/KPI.md` with detailed statistics on trip times, fleet utilisation, platooning, blockages, and roundabout throughput.

---

## Prerequisites

Before running the simulation, make sure you have the following installed:

### 1. SUMO (Simulation of Urban MObility)
Download and install SUMO from: https://sumo.dlr.de/docs/Downloads.php

After installation, set the `SUMO_HOME` environment variable to your SUMO installation folder. For example on Windows:
```
setx SUMO_HOME "C:\Program Files (x86)\Eclipse\Sumo"
```
Then add `%SUMO_HOME%\bin` to your system `PATH`.

### 2. Python 3.9+
Download from: https://www.python.org/downloads/

### 3. Python packages
Open a terminal and run:
```
pip install flask
```
The `traci` library comes bundled with SUMO — no separate install needed.

---

### 4. Android Studio
Install Android Studio so you can open and run the Trellis Transit mobile app:
https://developer.android.com/studio

After installing Android Studio:
- Open the trellis_transit_app folder as a project in Android Studio
- Install any recommended SDK components if prompted
- Open **Settings > Plugins** and make sure the following plugins are installed and enabled:
  - **Flutter**
  - **Dart**

Android Studio will usually prompt you to install the Dart plugin automatically when you install the Flutter plugin.

### 5. Flutter SDK
Install Flutter by following the official setup guide:
https://docs.flutter.dev/get-started/install

After installation, verify Flutter is set up correctly:
```bash
flutter doctor
```

### How to Navigate Inside SUMO-GUI
The follow is a list of useful tools/settings in the SUMO-GUI
- ***Start/Stop Buttons***: Found near the top of the screen. Allows you to start/stop the simulation. 
- ***Time***: Displays the current step the simulation is on
- ***Delay (ms)***: Increasing the delay will slow down how fast SUMO steps through the simualtion
- ***Locate > Vehicles > Track***: Allows you to track a specific pod in the network.
- ***Locate > Vehicles > Center***: Center the camera on a specific pod in the network.


## How to Run

### Step 1 — Open a terminal
Navigate to the `PodNet` folder:
```
cd path\to\PodNet
```

### Step 2 — Start the dispatcher
In a second terminal (also inside the `PodNet` folder), run:
```
python dispatcher.py
```
The dispatcher will start and connect to SUMO, spawn all 30 pods, and start them circulating. After a few seconds you will see:
```
Simulation started. Pods spawning and beginning circulation...
```
followed by a list of all available stops and an input prompt in the CLI.

---

## Requesting a Ride in The CLI

Type a pickup stop and a drop-off stop separated by a space, then press Enter:

```
Enter request or command: sha vaso
```

Stop names are flexible — you can type a partial name and the dispatcher will match it. If a stop name is ambiguous (e.g. a stop with both a northbound and southbound version), the dispatcher automatically picks the directionally closest one.

**Example requests:**
```
uc_tower campus_library
northern_dancer sirc
durham_college south_village
```

---

## Requesting a Platoon

A platoon sends multiple pods to the same route, travelling in convoy. Use:
```
platoon N PICKUP DESTINATION
```
where `N` is the number of pods (minimum 2).

**Example:**
```
platoon 3 uc_tower campus_farm
```

**NOTE:**
```
Incorrect platooning formation can occur if a new platoon is formed with pods that are far away from one another. This is due to to the pods being unable to catch up with one another due to the maximum speed cap. 
```

---

## Other Commands

| Command | What it does |
|---------|-------------|
| `help` | Show the command reference |
| `stops` | List all available stops |
| `edges` | List all road edges in the network |
| `status` | Show the current status of every pod |
| `platoons` | Show active platoons |
| `block E4` | Block road edge E4 (pods will reroute around it) |
| `unblock E4` | Remove the blockage on edge E4 |
| `blocks` | Show all currently blocked edges |
| `quit` | Stop the simulation and write the KPI report |

---

## REST API

A small web server runs on **http://localhost:5000** so that external applications (e.g. the Trellis Transit Mobile App) can submit ride requests without using the terminal.

| Endpoint | Method | Body | Description |
|----------|--------|------|-------------|
| `/request_ride` | POST | `{"pickup_station": "...", "dropoff_station": "..."}` | Request a ride |
| `/ride_status` | GET | — | Get the current ride state |
| `/cancel_ride` | POST | — | Cancel the active ride |
| `/review` | POST | `{"rating": 5, ...}` | Submit a post-ride review |

---

### Running the Trellis Transit Mobile app

Open Android Studio and load the trellis_transit_app project folder.

Before running the app:
- Make sure the **Flutter** and **Dart** plugins are installed
- Make sure an Android emulator is running, or a physical Android device is connected
- Make sure the baseUrl in the flask_api_service.dart file is configured to your setup (http://10.0.2.2:5000 works on our test setups)

You can then run the app directly from Android Studio on the selected device.

Alternatively, from a terminal inside the Flutter app folder, you can run:
```bash
flutter run
```

## Available Stops

Below is a sample of the stops available on the network. Type `stops` in the dispatcher to see the full list.

- north_oshawa_trellis
- north_oshawa_costco
- uc_tower
- campus_ice_center
- northern_dancer
- britannia_west / britannia_east
- campus_farm
- sirc
- durham_college
- campus_library
- campus_rec
- south_village
- windfields_farm
- taunton_stevenson / taunton_thornton / taunton_harmony / taunton_ritson / taunton_simcoe
- conlin_stevenson / conlin_simcoe / conlin_riverton / conlin_ritson
- east_residence
- smart_centers_plaza_north / south / west
- coldstream_park / coldstream_ritson
- taunton_wilson / taunton_grandview / taunton_clearbrook
- nebs
- jeanne_sauve_ps
- delpark
- townline_trellis
- sikorski_hall
- ummah_foundation
- ub

---

## Output Files

After a session ends (via `quit`), the following files are written to the `output/` folder:

| File | Contents |
|------|---------|
| `KPI.md` | Full performance report (trip times, fleet utilisation, platooning, blockages, roundabout throughput, route computation stats) |
| `tripinfo.xml` | Per-vehicle trip details from SUMO |
| `vehroutes.xml` | The exact route each vehicle took |
| `summary.xml` | Aggregate simulation statistics |
| `queues.xml` | Queue length data at intersections |

---

## KPI Report Sections

The `output/KPI.md` report contains these sections:

1. **Simulation Summary** — total steps, simulation time, real elapsed time, trip and platoon counts
2. **Trip Timing** — min/avg/max times for dispatch-to-pickup, dispatch-to-destination, and full round trip; per-pod breakdown and detailed trip log
3. **Fleet Utilisation** — how much of the simulation each pod spent actively on a trip vs. idle/circulating
4. **Platooning** — platoon count, average size, inter-pod gap statistics and violation count
5. **Blockages & Rerouting** — block events, durations, and which pods were rerouted
6. **Roundabout Throughput** — number of pod entries and throughput rate (pods/second) for each of the two roundabouts in the network
7. **Route Computation Performance** — how fast routes were calculated, broken down by algorithm (A* vs SUMO's built-in `findRoute`)

---

## Roundabout Throughput KPI

The simulation network contains **two roundabouts**. Their throughput is tracked automatically every simulation step and reported in `output/KPI.md`.

| Roundabout | Edges |
|------------|-------|
| Roundabout 1 | E81, E81.18, E81.8, E97, E98, E100, E121 |
| Roundabout 2 | E91, E95, E99, E104, E107, E108, E115, E116 |

**Throughput** is defined as the number of pod entries into the roundabout divided by the total simulation time in seconds (pods/second). An "entry" is counted each time a pod transitions from outside the roundabout to one of its edges.

---

## Project Structure

```
PodNet/
├── dispatcher.py       # Main simulation controller and pod dispatch logic
├── flask_bridge.py     # REST API server (ride request/status endpoints)
├── kpi_logger.py       # Metrics tracking and KPI report writer
├── osm.sumocfg         # SUMO configuration (network, routes, outputs)
├── osm.net.xml.gz      # Compressed road network (OpenStreetMap-based)
├── osm.poly.xml.gz     # Compressed polygon/visual layer for SUMO-GUI
├── routes.rou.xml      # Pod vehicle definitions and spawn times
├── types.add.xml       # Vehicle type definitions (cable_car type)
├── run.bat             # Shortcut to launch SUMO-GUI
├── build.bat           # Utility to regenerate background traffic routes
└── output/             # Simulation output files and KPI report
```

---

## Troubleshooting

**"sumo-gui is not recognised"** — SUMO is not on your PATH. Re-check that `%SUMO_HOME%\bin` is added to your system PATH and restart your terminal.

**"No module named traci"** — Make sure `%SUMO_HOME%\tools` is on your `PYTHONPATH`, or run the dispatcher from inside the SUMO tools folder. Alternatively: `set PYTHONPATH=%SUMO_HOME%\tools`.

**Pods not moving after startup** — Give it 10–15 seconds; all 30 pods take a moment to spawn and begin circulating.

**"No route found" errors** — The requested stop combination may not be reachable under current blockages. Try `unblock` on any blocked edges, or choose different stops.

**Flask port already in use** — Another process is using port 5000. Close it, or edit the `start_flask_thread(port=5000)` call in `dispatcher.py` to use a different port.



## How to Modify/Update the Simulator

***Code Modification***:
```
Below is a list of the python files, and what their role is in the system. Review these files to change the functionality of the simulator (Note: This may cause instability).
- dispatcher.py: Contains the main program logic and control, such as routing, platooning, the CLI interface, etc.
- flask_bridge.py: Flask based API layer that connects the Trellis Transit mobile app to the Python dispatcher and simulation logic.
- kpi_logger.py: Tracks simulation performance data, then writes that information into the output/KPI.md report at the end of the run.
```

***App Code Modification***:
```
The app code has several files organized into a set of standard folders:
- assets.images
- models
- providers
- screens
- services
- theme
- widgets
```

***SUMO XML Configuration File Modification***:
```
Below is a list of the SUMO XML files that can be modified (Note: This may cause instability, and cause the simulation to fail if not correctly configured).
- routes.rou.xml: Allows you to set per defined routes, and add/remove pods from the network.
- types.add.xml: Allows you configure the some of the pod parameters
```

***Generate a New Map***:
```
Use the OSM Web Wizard tool (Packaged with SUMO), to lookup and select a new map area using the world map or by providing coordinates. 
```

***Modifying The Rail Network***:
```
Use the Netedit Tool (Packaged with SUMO), and open the .sumocfg. This tool has many features for network creation. See the SUMO Documentation for more information: https://sumo.dlr.de/docs/Netedit/index.html
```

SUMO Documentation: https://sumo.dlr.de/docs/index.html


Acknowlegement:
```
Developed by Ethan Bradshaw, Muhammad Musa, Peter Hsu and Sohail Fraj for Ontario Tech University's 2025-2026 Capstone.

In colaberation with Trellis Transit. 
```