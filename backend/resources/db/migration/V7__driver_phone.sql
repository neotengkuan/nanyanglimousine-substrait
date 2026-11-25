-- The driver's phone, for the "WhatsApp driver" button on a case.
--
-- Bookings have carried `driver_name` since V1 but never a number, and wa.me needs one.
-- It is staff-only data: PublicBooking (the customer's tracking view) must not gain this
-- column, because a reference is the only credential there.
--
-- Nullable on purpose. Most existing and demo rows have no driver yet, and the button
-- says what is missing rather than linking to nothing.

ALTER TABLE bookings ADD COLUMN driver_phone VARCHAR(40) NULL;