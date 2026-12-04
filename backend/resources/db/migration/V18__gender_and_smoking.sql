-- 4 Dec 2026: gender and smoking, for drivers and for bookings (owner's request).
--
-- drivers.gender           : 'female' | 'male' | 'ask' (not answered), the driver's own answer.
-- bookings.passenger_gender: 'female' | 'male' | NULL (not said), the passenger's own answer.
-- bookings.passenger_smoker: 1 smoker, 0 non-smoker, NULL not said.
-- bookings.driver_gender_pref : 'any' | 'female' | 'male'. A preference other than 'any' is
--                            a requirement: only drivers who answered that gender are offered.
-- bookings.non_smoking_driver : 1 means only drivers who answered "non-smoker" are offered.
ALTER TABLE drivers ADD COLUMN gender VARCHAR(10) NOT NULL DEFAULT 'ask';
ALTER TABLE bookings ADD COLUMN passenger_gender VARCHAR(10) NULL;
ALTER TABLE bookings ADD COLUMN passenger_smoker TINYINT(1) NULL;
ALTER TABLE bookings ADD COLUMN driver_gender_pref VARCHAR(10) NOT NULL DEFAULT 'any';
ALTER TABLE bookings ADD COLUMN non_smoking_driver TINYINT(1) NOT NULL DEFAULT 0;
