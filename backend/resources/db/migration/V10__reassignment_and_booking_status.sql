-- Driver reassignment, and the booking status on a check case.
--
-- ## Reassignment
--
-- When the driver on a booking changes, the old driver's link must stop working: it is a
-- credential for "you are this trip's driver", and handing it to the new driver is worse
-- than useless — the person at the kerb has to be the one the office appointed.
--
-- The live token lives in `booking_acknowledgements` (one row per booking and role, V6).
-- Reassigning replaces that row's token, so a voided token would simply vanish and an old
-- link would look like a mistyped one. This table keeps them, with the reason, so the page
-- can say "This trip has been reassigned" instead of "not a valid link" — which is the
-- difference between a driver retrying a dead link and a driver knowing to ask the office.
--
-- The row also carries who held it, so the record answers "which driver could that link
-- have been used by" after the fact.
--
-- ## Booking status on a case
--
-- A "booking not confirmed" case is only useful if the queue shows the booking's status
-- next to it; the same column also lets staff see, at a glance, that a no-show case is
-- against a trip that was still pending.
--
-- Single-clause statements only, as V2/V4/V8/V9 warn: OceanBase rejects combined ALTERs.

CREATE TABLE voided_ack_tokens (
    token               CHAR(43)      NOT NULL,
    booking_id          BIGINT        NOT NULL,
    role                VARCHAR(12)   NOT NULL,
    driver_name         VARCHAR(120)  NULL,
    reason              VARCHAR(32)   NOT NULL,
    voided_at           DATETIME      NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (token),
    KEY ix_voided_booking (booking_id)
) DEFAULT CHARSET=utf8mb4;

ALTER TABLE cases ADD COLUMN booking_status VARCHAR(20) NULL;