# Changelog – Heat Pilot

[![Buy me a coffee at ko-fi.com](https://storage.ko-fi.com/cdn/kofi3.png?v=6)](https://ko-fi.com/clahen86)

Like it? A coffee helps me keep making it – thank you! ☕

Newest first. Each version lists what changed since the one before.

## 0.38.1 – 2026-12-23
- Aqara E1: the room temperature is sent in tenths of a degree (20.6, not 21), so the valve no longer stops half a degree short
- A valve that drops to its own sensor (an E1 restarting on weak batteries) gets the room temperature at once when it is put back, instead of up to five minutes later - it no longer opens fully on its own cold reading

## 0.38.0 – 2026-12-23
- A valve that hardly opens while the room stays cold (an Aqara W600 creeping at a steady setpoint) is asked 2° more until the room is close to its target, then back - the room now gets warm
- Heat Pilot no longer restarts Zigbee2MQTT, ZHA or Matter by itself. Quiet valves were taken for a dead radio, and each restart dropped every Zigbee device in the house. The warning stays and suggests restarting it yourself
- An Aqara E1 that only reports when something changes counts as fallen off the network after 12 quiet hours, not 3

## 0.37.4 – 2026-12-22
- What Heat Pilot really saves (weather-corrected, with how sure it is) is now on its sensor too, so a dashboard like Dash Pilot can show it

## 0.37.3 – 2026-12-18
- Bugfix

## 0.37.2 – 2026-12-14
- Smoother on slower phones, looking the same: the 3D house's snow, rain and fire rest while the house is out of sight, a room's page is open over it or something is being typed – and go on where they were
- Lighter: the page, the 3D library and the status are sent compressed when the browser takes it (about a fifth of the size)

## 0.37.1 – 2026-12-14
- A new icon and logo: a flame in a house

## 0.37.0 – 2026-12-14
- A thermostat for every room in Home Assistant (climate entities from the Varmepilot integration): the usual thermostat cards, automations, Assist ("set the living room to 22") and Google/Apple Home. A temperature set there holds until the plan's next change; auto goes back to the plan; the boost preset warms for an hour
- Holds can last "until the plan's next change" or "until resumed" (heat_pilot.set_temperature with until)
- Your own week plan per room: tap the hours, copy Monday to all days or another room's week – or follow a Home Assistant Schedule helper. Days you don't plan keep what was learned
- Boiler / heat pump on demand: one switch (or the boiler's own thermostat) on while a room needs heat, off when none does – at least 6 minutes at a time, and on again when control stops
- A heater on a switch (a panel heater on a smart plug) in a room with a temperature sensor is found, and Heat Pilot is its thermostat
- No window sensor: a room whose temperature falls 1 °C in 10 minutes isn't heated for 20 minutes
- The welcome guide shows each room's thermostats and temperature sensor (pick another sensor right there) and asks about sending errors anonymously
- Safer: turning the heat down (a window, everyone away) no longer waits behind a routine retry; handing the curve, tank, ventilation or boiler back is kept until it's confirmed, also over a restart; a hot-water tank whose thermometer went quiet is never cooled below normal on its old value; the heating curve is only changed on half an hour that really was cold
- The room temperature reaches the valve's input also when the valve's parts were renamed, in the valve's own unit and range
- Docker: a new install asks for a key (written to the log, or HP_KEY); one already running stays open and asks you to set HP_KEY in its log – as a Home Assistant add-on nothing changes
- A heater on a switch is turned off when its room leaves control or its temperature sensor is gone – never left running blind
- README: what each thermostat can do
- A warm-up once begun carries on until comfort for radiators too – worked out anew each minute, a study's valve went 18 → 20 → 18 every few minutes before 8 o'clock and the room was never warm
- A short comfort (an hour) that ended still cold now counts as late, so the room starts earlier next time – before, only "warm long before" was learned and the start drifted later and later
- "Learn comfort from turning" is now a setting of its own, off unless you turn it on: the room's comfort temperature only changes when you change it

## 0.36.2 – 2026-12-14
- A room already warmer than its heat model says it can get (a floor-heated bathroom) no longer preheats all night: the model isn't used then, the learned minutes per degree are - and only from 0.5 °C short, so the last few tenths no longer make the warm-up look endless

## 0.36.1 – 2026-12-08
- Water floor heating: the plan no longer jumps up and down. A warm-up once begun carries on until comfort, and short breaks (up to 3 hours) between used hours stay warm - the floor can't follow them anyway. Radiators and electric floors are unchanged

## 0.36.0 – 2026-12-04
- Each room learns its own heat model: how fast it warms, cools and gets sun. The room page shows how well it forecasts and how often the room was warm on time. Once it forecasts well (after about 5 days) it decides when to start heating
- Slow floors stop early by as much as they keep rising after the heat is off, so rooms no longer overshoot
- One plan: the 24 hours shown are worked out by the same rules that control the room now, from how cool the room will be by then
- Heat pumps follow the price divided by how well they work then. Cold and defrost hours cost more, and no heat is shifted on a flat tariff
- Heat pumps stay on or off at least 10 minutes
- Heating curve: when Home Assistant can set the heat pump's or boiler's curve, it is tuned one step a night to the coolest water that keeps the rooms warm. It starts in shadow, moves at most three steps, and goes back when control is turned off
- New warnings: a radiator that gets no hot water while the other rooms warm up, and a valve open in a room that is already warm
- District heating: cooling is measured on the water that really ran. Floors only take extra heat if it really cools the water better
- The measured saving shows how certain it is (±)
- Fixes: heating no longer starts at a time already past or from the wrong day's hours. It heats up to the warmer evening temperature, the autumn night's repeated hour is handled, and a flat tariff no longer counts as cheap. A tank never seen hot gets its weekly heat-up, and °F tanks work. Ventilation in shadow no longer stops the heating. Error readings (-40, 85) are never used or sent to valves. One room that fails no longer stops the others, and turning off always goes through. Saving hot water times no longer fails

## 0.35.0 – 2026-11-30
- 3D house through the year: snow and a snowman in frost, autumn leaves and orange trees, blossom and flower beds in spring. Rain and snow fall, and fog and grey skies dim the light
- Holidays in 3D: coloured Christmas lights along the roof (lit by day too), a Christmas tree with lights and a star, and a wreath on the front door. Also fireworks on New Year's Eve, Easter eggs, a Midsummer bonfire, Halloween pumpkins and a Shrovetide barrel
- Opens without the flat house flashing first: once 3D has worked on a phone, the last picture of the 3D house shows at once and the live house takes over. The 3D code starts loading as the page opens

## 0.34.1 – 2026-11-30
- 3D house: rooms side by side get one ordinary door between them, as in the flat house – no wall taken away between kitchen and living room any more. Inner doors have a frame and stand open, so they look like doors and not holes

## 0.34.0 – 2026-11-30
- The house in 3D: your floor plan with walls, doors, windows and furniture, real light and soft shadows, each room's warmth as a glow in the floor and its temperature on top. Turn and zoom it with your fingers, tap a room to open it. Evenings light up the windows, and Christmas brings lights along the walls. A phone that can't draw 3D keeps the flat house
- Doors and windows: guessed from your plan, and moved by hand under "Doors and windows" – tap a wall to put one there, tap one to remove it, drag to move it. Kept per floor
- The flat house got brick walls, floors, furniture and lit windows
- Rooms: a heat pump's settings, cars and override entities that show up as thermostats are no longer taken for rooms

## 0.33.0 – 2026-11-29
- Rooms with valves that never say whether they heat (Aqara E1 and others) are now seen heating – from the valve position where it is told, else from the setpoint above the room. So they learn how fast they warm up, and the sun is no longer credited with the radiator's heat
- Warm on time: every comfort start that came late or early moves that room's next start a little, until it fits
- New warning: a valve that stays almost closed while the room is cold and the valve is asked to heat – try calibrating it
- New warning: a window contact that has stopped responding (an open window would go unnoticed)
- Floor heating lets go earlier when the room is still warming up, so the floor's after-heat doesn't overshoot
- "Everyone away" from the front door alone needs the phones to be away too, when phones are tracked
- The saving measured on the district heating meter: heat use against the outdoor temperature before and after Heat Pilot took over, shown when there are enough days

## 0.32.1 – 2026-11-29
- The watchdog only restarts Zigbee2MQTT, ZHA or Matter when it can help: when a thermostat answers but doesn't obey, or the whole radio is quiet. Thermostats that have fallen off the network while the rest of the radio works fine (their router – a bulb – switched off at the wall) only get the warning, instead of a restart of every device every 2 hours. Nor again when the last restart didn't bring the same ones back

## 0.32.0 – 2026-11-28
- Ask your AI about the heating in your own words: "is it cold in Lilly's room?", "when will the living room be warm?", "why is the bathroom heating?". The Varmepilot integration (0.16.0) gives Home Assistant's AI assistants (Google, ChatGPT, Claude or a local one) a tool to look it up – turn on "Varmepilot" once in the assistant's settings. Only reads; without an AI nothing changes

## 0.31.0 – 2026-11-26
- A thermostat that has gone silent (nothing reported for 3 hours, while Zigbee2MQTT keeps showing its last state) is shown as "Thermostat not responding" - one fell off the network and kept heating a bathroom for a day without a word
- "Off" that isn't followed counts too: told off for 20 minutes and still heating, the thermostat doesn't obey (and two rooms on one radio restart it, as for setpoints)
- Turned off because the room is warm enough, a thermostat also gets the room's target as its setpoint - not an old 22 °C shown while it rests
## 0.30.2 – 2026-11-23

- A thermostat that falls back to its old setpoint soon after Heat Pilot set it (an Aqara E1 restarting on weak batteries) is no longer taken as turned by hand - so its old value isn't copied to the room's other thermostats or learned as the room's comfort. It is sent again next round

## 0.30.1 – 2026-11-21

- The ventilation no longer looks for an old AppDaemon app's limits at start - it uses its own and what you set

## 0.30.0 – 2026-11-20

- Lost room sensor: after 15 minutes the thermostat is put back on its own sensor, so it never regulates on an old number
- Floor heating in safe mode while the room sensor is lost: it holds the room's setback temperature until the sensor is back (the thermostat isn't in the room)
- New warning "Room sensor not responding" after 30 minutes - in the app and to the chosen phones; the room shows "Safe mode"
- Everything returns to normal by itself when the sensor is back

## 0.29.6 – 2026-11-20

- Home Assistant now downloads the ready-made app (amd64/aarch64) instead of building it on your machine: faster updates and no build leftovers on the disk

## 0.29.5 – 2026-11-19

- Rain looks like rain (blue slanted drops), snow is visible, no sun or moon in bad weather, a bare tree in snow

## 0.29.4 – 2026-11-17

- Sonoff TRVZB: recognised by its Zigbee2MQTT name, room temperature sent with the newer part names

## 0.29.3 – 2026-11-16

- Floor heating: a valve that can be turned off is turned off when the room is over its target (a W600 kept ~17 % open at 2 degrees less), and back on at the target
- Store and update links open right inside Home Assistant
- Open menus and the place on the page stay after a change

## 0.29.2 – 2026-11-15

- Setup: maker and model from another device of the same integration when missing
- Setup names - people found also with æ/ø/å, rooms stay

## 0.29.1 – 2026-11-14

- Setup names nearly whole - only people (also Lilly's), rooms, zones, home and device names swapped

## 0.29.0 – 2026-11-14

- How it is set up goes with the daily question (names cleaned), Share my setup for the full names

## 0.28.0 – 2026-11-14

- Hot water - the tank heated when power is cheap

## 0.27.0 – 2026-11-14

- Update card (new version, your error fixed) and the version in the daily question

## 0.26.0 – 2026-11-14

- L-shaped rooms (parts), sloped inner walls, a garden with season plants and soft shadows

## 0.25.1 – 2026-11-14

- The two outer front walls are low, solid walls with a white top

## 0.25.0 – 2026-11-14

- A nicer house (walls, windows, wood floors, light) and Fit the plan - drag the rooms to match your own floor plan

## 0.24.0 – 2026-11-14

- Suggestions of the other apps (fits your home, from the same developer)

## 0.23.0 – 2026-11-14

- New look in the family of Energy Pilot - the house in 3D with glowing rooms, seasons and holidays, thermostat dials, a floating menu
- Help under Settings
- Warm-on-time counted right

## 0.22.2 – 2026-11-14

- Errors from Home Assistant restarting or the network (502, timeout, no connection) are not reported
- The real version in errors (was 'dev')

## 0.22.1 – 2026-11-14

- The Send button shows on the add-on's own page (colours without Home Assistant's theme)

## 0.22.0 – 2026-11-14

- Help - get help, answers from the developer, errors sent anonymously

## 0.21.0 – 2026-11-12

- The ventilation card - a glowing ring with the step, and the heat exchanger as a live picture: cold air in turning warm, used air out turning cool

## 0.20.2 – 2026-11-12

- The ventilation card takes the height it needs on a sections dashboard

## 0.20.1 – 2026-11-12

- The ventilation card a little bigger - a live heat exchanger line, a soft glow and air in the state's colour

## 0.20.0 – 2026-11-12

- Heat Pilot can run the ventilation (shadow first): the unit in manual then the step, back to automatic on hand-back
- The unit's own modes and turns by hand are left alone
- Pre-cooling before a warm day
- The card's buttons (boost, away, auto) through heat_pilot.ventilation

## 0.19.1 – 2026-11-12

- Ventilation card in shadow says what Heat Pilot would do beside the unit's real step

## 0.19.0 – 2026-11-12

- Ventilation card - one slim line: the step the unit runs on, why, and what matters now
- Folds open on a tap

## 0.18.4 – 2026-11-12

- Floor heating with a slow valve - a room more than half a degree over is asked 2° less until it's back at its target, so the valve closes

## 0.18.3 – 2026-11-12

- No flashing on refresh - the page is left alone when nothing changed, and the painted house is kept when nothing in it changed

## 0.18.2 – 2026-11-12

- CO2 goes straight to full air at the limit (1200, or what AppDaemon learned) - a middle level hardly lowers it
- Low when it's cold outside and the air is fine

## 0.18.1 – 2026-11-12

- No blinking - the air colours stand still, the deciding room breathes slowly, and the animations keep their place when the page refreshes

## 0.18.0 – 2026-11-12

- Ventilation in shadow - each room counts for what the air can do there (vents in/out), shower, damp, dust, CO2, night, dew point
- Agreement with what runs the unit
- The unit in the attic, room air colours and the deciding room in the house

## 0.17.0 – 2026-11-12

- Painted house - real weather, time of day, seasons and Danish holidays

## 0.16.0 – 2026-11-12

- Watchdog - thermostats that don't obey
- Restarts Zigbee2MQTT, ZHA or Matter when turned on

## 0.15.4 – 2026-11-12

- A room can be set to learn nothing (own hours and comfort)

## 0.15.3 – 2026-11-12

- Room card takes the section's full width by default

## 0.15.2 – 2026-11-12

- Room card and its editor work before a room is chosen

## 0.15.1 – 2026-11-12

- Room card names every reason
- Card background

## 0.15.0 – 2026-11-12

- Room card (dial, boost, +/-, the day) and the companion integration whose services are never learned from

## 0.14.1 – 2026-11-12

- Aqara W600 takes the room temperature too

## 0.14.0 – 2026-11-12

- Room temperature to the valves, too-warm warning, battery by voltage, forget a learned comfort

## 0.13.6 – 2026-11-12

- A valve swapping temperature sensor (Aqara E1) isn't taken as turning by hand

## 0.13.5 – 2026-11-11

- Room settings follow water floor heating: setback and night shown and chosen at most 2 degrees below comfort, following comfort up, with a short note

## 0.13.4 – 2026-11-11

- Water floor heating never more than 2 degrees below comfort (slow floors)
- Electric floor heating (measures its own power) sets back freely

## 0.13.3 – 2026-11-11

- No blink every 30 s: pages fade in only when opened, not when the numbers refresh

## 0.13.2 – 2026-11-11

- Livelier front page: sky with sun or moon on its arc, drifting clouds after the forecast, rain and snow, stars
- Tiled roof with the chimney on it and smoke by how many rooms heat
- Lamps in occupied rooms
- House first, warnings folded into one line
- Names never cut

## 0.13.1 – 2026-11-11

- Sun per hour from the best forecast the home has (Solcast, Open-Meteo, Energy dashboard/Forecast.Solar, cloud cover, weather)
- Sun gain learned as a clear day's

## 0.13.0 – 2026-11-10

- Simpler: front page with the extras under More
- Settings in four folded groups with adjustments behind Adjust
- Room page with comfort, hours and night up front
- Plain words
- One button to control the whole house

## 0.12.0 – 2026-11-10

- Control room by room (shadow first, only what changes, cloud pace, retry, echo guard, summer valve exercise)
- °F homes
- 7 languages
- Night hours to choose
- Thermostats without a room become rooms
- Docker
- README

## 0.11.3 – 2026-11-10

- Smoke rises from the chimney top (chimney in front of the roof), clearer

## 0.11.2 – 2026-11-10

- No kr per MWh until the utility's bonus/penalty is set
- Warm-on-time shown once Heat Pilot controls (in shadow another system heats)

## 0.11.1 – 2026-11-10

- District heating: the live supply/return, never a monthly/yearly average (Kamstrup readers have both)
- Kept cooling starts over when the meter sensor changes

## 0.11.0 – 2026-11-10

- Welcome guide
- Room page with plain-language why and a 48-hour chart
- Clearer Plan tab (full names, temperatures, real times, tap a room)
- Savings in plain words
- Rooms open by address

## 0.10.1 – 2026-11-10

- Fix: room kinds shown in the language again (clashed with message names)
- Heating type shown and chosen right

## 0.10.0 – 2026-11-10

- The rest from AppDaemon, made general: evening comfort, learned comfort, room heat-loss model, sun model, cold snap, no-show, strategies, floor heating follows the floor, floor buffer for district heating, doors vs windows (and doors chosen per room)

## 0.9.1 – 2026-11-10

- Holiday text without the fixed time

## 0.9.0 – 2026-11-10

- Adjustable: easy choices under each feature and in General
- Rooms with − / + and hour pickers

## 0.8.0 – 2026-11-10

- Step 7: house drawn by floors (basement below ground), roof, smoke, sun/moon
- Home Assistant's language
- Bigger rooms on phones
- Dashboard card + sensor.varmepilot
- Monthly report

## 0.7.0 – 2026-11-10

- Step 6: warnings (mould, air, window, offline, battery, not warming, district cooling) shown in the app
- Messages only to chosen phones, each kind can be turned off, no repeats, quiet at night

## 0.6.0 – 2026-11-10

- Step 5: ventilation found across brands (levels, four temperatures, bypass)
- Boost after shower, CO2/humidity, free cooling
- No heating while it or another system cools

## 0.5.0 – 2026-11-10

- Step 4: district heating cooling (meter found by itself, weighted by water, bonus/penalty, gentle heat-up when poor)
- Electric rooms follow the price
- Published for Energy Pilot

## 0.4.0 – 2026-11-10

- Step 3: people (phones away, on the way home, whose room), holiday (long away or calendar), summer off

## 0.3.0 – 2026-11-10

- Step 2: CO2/humidity/lights, shower hold, sun, weather-aware heat-up, front door away, turned by hand with echo guard
- Features found by themselves, can be turned off, hidden when missing

## 0.2.0 – 2026-11-10

- Smarter: learns when rooms are used (10 days of history at once) and how fast they heat, starts in time
- New look with house, sentence, metrics, plan

## 0.1.0 – 2026-11-10

- Heat Pilot, step 1: finds rooms, thermostats and sensors
- Brand profiles
- Shadow plan and panel
- Add-on: config, Dockerfile, docs, CI
