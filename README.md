# Laundry Booking (Wendelius) for Home Assistant

Unofficial custom integration for laundry room booking systems by Wendelius/Washserv (`https://your-building.wendelius.info`). It signs in like the booking website and shows your bookings and free slots in Home Assistant.

> The booking system has no public API. This integration uses the same requests as the website, which can change without notice. Use it at your own risk.

## Installation

Home Assistant 2026.11 and later (HACS is built in as the Marketplace):

1. *Settings → Marketplace → Add via link*, paste `https://github.com/icystorm/ha-laundry-booking-wendelius`.
2. Download *Laundry Booking (Wendelius)* and restart Home Assistant.
3. *Settings → Devices & services → Add integration → Laundry Booking (Wendelius)*. Enter your building's booking site address, your tag ID or email, and your PIN or password.

**Already installed by hand?** Download it through the Marketplace as above and restart. It replaces the files in `custom_components/waschkueche`. Do **not** remove or re-add the integration: the existing entry, its entities and their IDs stay as they are.

## Entities

Entity IDs below are for a German setup (device "Waschküche"). Home Assistant builds new IDs from area, device and entity name, so yours may differ, e.g. `sensor.laundry_room_next_booking`.

| Entity | Description |
| --- | --- |
| `sensor.waschkuche_nachste_buchung` | Start of your next booking (`end`, `pass` as attributes) |
| `sensor.waschkuche_nachste_buchung_text` | The same as short text, e.g. "Tomorrow 14–18" |
| `sensor.waschkuche_nachster_freier_slot` | Start of the next free slot that is not watched |
| `sensor.waschkuche_nachster_freier_slot_text` | The same as short text |
| `sensor.waschkuche_aktuelle_buchung` | Slot running now: `keine`, `gebucht` (door not opened yet) or `gestartet` |
| `sensor.waschkuche_freie_slots` | Number of free slots; full slot grid as attributes |
| `sensor.waschkuche_verbleibende_buchungen` | Bookings you can still make |
| `sensor.waschkuche_vormerkungen` | Watched slots (`entries`, `slots` as attributes) |
| `calendar.waschkuche_meine_buchungen` | Your bookings as calendar events |

Data is fetched every 5 minutes and right after each slot change.

## Actions

| Action | What it does |
| --- | --- |
| `waschkueche.toggle` | Like a tap on a calendar cell: books a free slot, cancels your own, or watches a taken slot (also a free one when no booking is left). Returns `result`. |
| `waschkueche.book_next` | Books the next free slot that is not watched. Returns the slot. |
| `waschkueche.book` / `waschkueche.cancel` | Books a free slot / cancels one of yours. |
| `waschkueche.watch` / `waschkueche.unwatch` | Adds / removes a watched slot. |
| `waschkueche.rebook` | Cancels the running, not yet started own slot and books it again right away. |

All actions except `rebook` and `book_next` take `date` and `slot` (number of the slot on that day, from 1).

## Watched slots

A watched slot is booked automatically as soon as it is free and you have a booking left. If it becomes free while you have no booking left, it stays watched and you get the `slot_free_no_quota` event. With the option *Swap* turned on, your latest booking that lies after the watched slot is cancelled and the watched slot is booked instead; the cancelled slot is then watched. Swap is off by default, because it cancels a real booking.

## Options

*Configure* on the integration:

- Maximum simultaneous bookings (default 2)
- Extend the running slot automatically (default off): while the door has not been opened, the running slot is cancelled and booked again every 20 minutes, until 16 minutes before it ends.
- Swap a later booking for an earlier watched slot (default off)

## Events

The integration fires `waschkueche_event` with `type`, `date`, `slot`, `start` and `end`:

| `type` | When |
| --- | --- |
| `external_booking` / `external_cancellation` | A slot was booked or cancelled outside Home Assistant |
| `auto_booked` | A watched slot was booked |
| `swapped` | A watched slot was booked in exchange for a later one (`swapped_date`, `swapped_slot`, ...) |
| `swap_failed` | Swapping did not work (`restored`: whether the later slot is booked again) |
| `slot_free_no_quota` | A watched slot is free, but no booking is left |
| `rebook_failed` | Extending the running slot failed; the slot may be lost |

## Blueprints

Notifications are blueprints, so everyone picks their own phone. German and English texts.

| Blueprint | Import |
| --- | --- |
| Notifications for the events above, with Cancel / Book buttons | [![Import](https://my.home-assistant.io/badges/blueprint_import.svg)](https://my.home-assistant.io/redirect/blueprint_import/?blueprint_url=https%3A%2F%2Fgithub.com%2Ficystorm%2Fha-laundry-booking-wendelius%2Fblob%2Fmain%2Fblueprints%2Fautomation%2Flaundry_booking%2Fnotifications.yaml) |
| Reminder before your slot | [![Import](https://my.home-assistant.io/badges/blueprint_import.svg)](https://my.home-assistant.io/redirect/blueprint_import/?blueprint_url=https%3A%2F%2Fgithub.com%2Ficystorm%2Fha-laundry-booking-wendelius%2Fblob%2Fmain%2Fblueprints%2Fautomation%2Flaundry_booking%2Freminder.yaml) |
| Connection lost | [![Import](https://my.home-assistant.io/badges/blueprint_import.svg)](https://my.home-assistant.io/redirect/blueprint_import/?blueprint_url=https%3A%2F%2Fgithub.com%2Ficystorm%2Fha-laundry-booking-wendelius%2Fblob%2Fmain%2Fblueprints%2Fautomation%2Flaundry_booking%2Fconnection.yaml) |
| Live Activity (iPhone) | [![Import](https://my.home-assistant.io/badges/blueprint_import.svg)](https://my.home-assistant.io/redirect/blueprint_import/?blueprint_url=https%3A%2F%2Fgithub.com%2Ficystorm%2Fha-laundry-booking-wendelius%2Fblob%2Fmain%2Fblueprints%2Fautomation%2Flaundry_booking%2Flive_activity.yaml) |

The Cancel / Book buttons in the reminder are handled by the notifications blueprint.
