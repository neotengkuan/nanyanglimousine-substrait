-- After-trip feedback (1 to 5 stars and a message) from the passenger and the driver, and the
-- driver's car plate, which the driver can now give on their own "update my details" page.
-- One change per statement: OceanBase rejects a multi-clause ALTER (see tests/migrations.py).

ALTER TABLE booking_acknowledgements ADD COLUMN rating TINYINT NULL;

ALTER TABLE booking_acknowledgements ADD COLUMN rating_comment VARCHAR(1000) NULL;

ALTER TABLE booking_acknowledgements ADD COLUMN rated_at DATETIME NULL;

ALTER TABLE bookings ADD COLUMN driver_plate VARCHAR(20) NULL;
