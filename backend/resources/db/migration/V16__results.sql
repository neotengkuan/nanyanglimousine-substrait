-- 3 Dec 2026: the Results page (evidence for an SME AI Impact Awards nomination).
-- One clause per ALTER, for the OceanBase rule the other migrations follow.
--
-- test_booking  : kept out of every result. Everything booked before this migration was a
--                 prototype test, so it is marked as test here, and new bookings count unless
--                 staff tick "Test" on the dispatch board.
-- confirmed_at, driver_assigned_at, completed_at : stamped once, in Singapore time like the
--                 app's other stamps, for "minutes from booking to confirmed".
ALTER TABLE bookings ADD COLUMN test_booking TINYINT(1) NOT NULL DEFAULT 0;
ALTER TABLE bookings ADD COLUMN confirmed_at DATETIME NULL;
ALTER TABLE bookings ADD COLUMN driver_assigned_at DATETIME NULL;
ALTER TABLE bookings ADD COLUMN completed_at DATETIME NULL;
UPDATE bookings SET test_booking = 1;
