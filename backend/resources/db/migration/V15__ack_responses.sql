-- The answers besides "OK" (2 Dec 2026), matching the Power Automate response flows:
--   passenger at T-60: cancel  (asks not to proceed)       driver at T-60: unable (cannot do the job)
--   passenger at T-15: help    (cannot find the driver)    driver at T-15: issue  (reports a problem)
-- The latest answer per person, its note and time. One change per statement (OceanBase).

ALTER TABLE booking_acknowledgements ADD COLUMN response VARCHAR(12) NULL;

ALTER TABLE booking_acknowledgements ADD COLUMN response_note VARCHAR(1000) NULL;

ALTER TABLE booking_acknowledgements ADD COLUMN responded_at DATETIME NULL;
