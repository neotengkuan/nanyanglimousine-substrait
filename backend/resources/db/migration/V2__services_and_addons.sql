-- Move bookings onto the real service types and add-on set from knowledge.json.
--
-- Every statement is a single logical change: OceanBase rejects combined multi-clause
-- ALTERs, and a failed statement here would wedge later deploys until the Flyway
-- history row is repaired in the portal's Database tab.

-- The old four-class fleet is replaced by the two vehicles the company operates, so the
-- column now holds knowledge.json vehicle keys rather than invented class codes.
ALTER TABLE bookings CHANGE COLUMN vehicle_code vehicle_key VARCHAR(32) NOT NULL;

-- Which service was booked (point_to_point, airport_arrival, airport_departure,
-- hourly_charter). Existing rows were all transfers.
ALTER TABLE bookings ADD COLUMN service_type VARCHAR(32) NOT NULL DEFAULT 'point_to_point';

ALTER TABLE bookings ADD COLUMN large_luggage INT NOT NULL DEFAULT 0;

ALTER TABLE bookings ADD COLUMN small_luggage INT NOT NULL DEFAULT 0;

-- Luggage was a single count before; carry it over as large luggage best effort.
UPDATE bookings SET large_luggage = luggage WHERE luggage > 0;

ALTER TABLE bookings ADD COLUMN flight_number VARCHAR(20) NULL;

ALTER TABLE bookings ADD COLUMN cross_border TINYINT(1) NOT NULL DEFAULT 0;

ALTER TABLE bookings ADD COLUMN meet_and_greet TINYINT(1) NOT NULL DEFAULT 0;

ALTER TABLE bookings ADD COLUMN infant_seat TINYINT(1) NOT NULL DEFAULT 0;

ALTER TABLE bookings ADD COLUMN booster_seat TINYINT(1) NOT NULL DEFAULT 0;

ALTER TABLE bookings ADD COLUMN bicycle_rack TINYINT(1) NOT NULL DEFAULT 0;

ALTER TABLE bookings ADD COLUMN card_payment TINYINT(1) NOT NULL DEFAULT 0;

-- The retired class codes no longer resolve to a vehicle name; point them at the
-- equivalent vehicle that does exist so old rows still render sensibly.
UPDATE bookings SET vehicle_key = 'toyota_alphard_vellfire' WHERE vehicle_key IN ('mpv', 'executive');

UPDATE bookings SET vehicle_key = 'mercedes_v_series' WHERE vehicle_key IN ('luxury', 'van');

-- The single `luggage` and `airport_pickup` columns are superseded by the split counts
-- above. They are kept (now nullable, unused) rather than dropped: dropping gains
-- nothing here and is harder to undo.
ALTER TABLE bookings MODIFY COLUMN luggage INT NULL;

ALTER TABLE bookings MODIFY COLUMN airport_pickup TINYINT(1) NULL;