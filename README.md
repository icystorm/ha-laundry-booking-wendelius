# Laundry Booking (Wendelius) for Home Assistant

Unofficial custom integration for laundry room booking systems by Wendelius/Washserv (`https://<your-building>.wendelius.info`). It signs in like the booking website and shows your bookings and free slots in Home Assistant.

> The booking system has no public API. This integration uses the same requests as the website, which can change without notice. Use it at your own risk.

## Installation

Home Assistant 2026.11 and later (HACS is built in as the Marketplace):

1. *Settings → Marketplace → Add via link*, paste `https://github.com/icystorm/ha-laundry-booking-wendelius`.
2. Download *Laundry Booking (Wendelius)* and restart Home Assistant.
3. *Settings → Devices & services → Add integration → Laundry Booking (Wendelius)*. Enter your building's booking site address, your tag ID or email, and your PIN or password.

**Already installed by hand?** Download it through the Marketplace as above and restart. It replaces the files in `custom_components/waschkueche`. Do **not** remove or re-add the integration: the existing entry, its entities and their IDs stay as they are.

## Entities

| Entity | Description |
| --- | --- |
| `sensor.waschkuche_nachste_buchung` | Start of your next booking |
| `sensor.waschkuche_aktuelle_buchung` | State of the slot running now |
| `sensor.waschkuche_freie_slots` | Number of free slots; full slot grid as attribute |
| `sensor.waschkuche_verbleibende_buchungen` | Bookings you can still make |
| `calendar.waschkuche_meine_buchungen` | Your bookings as calendar events |

Data is fetched every 5 minutes.

## Actions

| Action | What it does |
| --- | --- |
| `waschkueche.book` | Books a free slot. Needs `date` and `slot` (1–4). |
| `waschkueche.cancel` | Cancels one of your bookings. Needs `date` and `slot`. |
| `waschkueche.rebook` | Cancels the running, not yet started own slot and books it again right away. |

## Options

*Configure* sets the maximum number of simultaneous bookings (default 2).
