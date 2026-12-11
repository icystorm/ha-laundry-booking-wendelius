# Changelog

## 0.3.0

- Watched slots in the integration: `watch`, `unwatch` and `toggle` actions, a "Watched slots" sensor, automatic booking as soon as a watched slot is free, and optional swapping (off by default).
- Option to extend the running slot automatically while the door has not been opened (off by default).
- Extra fetch right after each slot change, with the slot times from the booking site.
- `waschkueche_event` for bookings and cancellations made outside Home Assistant, automatic bookings, swaps and failed extensions.
- New sensors: next free slot, next free slot text, next booking text.
- New actions: `toggle` and `book_next`.
- Blueprints for notifications, reminder, connection lost and the iPhone Live Activity, in German and English.
- Entity names, actions and messages in German and English.

## 0.2.1

- Setup hint for the booking site address passes Home Assistant's checks.

## 0.2.0

- New name: Laundry Booking (Wendelius). Installable and updatable through the Home Assistant Marketplace (HACS).
- The booking site address is no longer pre-filled when adding the integration; existing setups keep theirs.
- No functional changes otherwise.

## 0.1.2

- Fetching and extending run one after the other, never at the same time.
