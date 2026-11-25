-- Acknowledgement links: one per booking per role (driver, passenger).
--
-- The token IS the credential — the page it opens is public, because a driver and a
-- passenger cannot have logins (out of scope) and a link that needs one would never be
-- used. So it is a long random value (43 chars = 32 bytes of base64url) with a unique
-- index, and the page shows one booking and no contact details.
--
-- One row per (booking, role) is the whole model: the driver's row also carries
-- `arrived_at`, the separate "I've arrived at the pickup point" confirmation, which is
-- NOT the same fact as acknowledging the trip. A driver can accept a booking and still
-- not be at the kerb, and the 15-minute check needs exactly that distinction.
--
-- `arrived_at` is never written on the passenger row; the API refuses that combination
-- rather than leaving the column to mean "somebody arrived".

CREATE TABLE booking_acknowledgements (
    id                  BIGINT        NOT NULL AUTO_INCREMENT,
    booking_id          BIGINT        NOT NULL,
    role                VARCHAR(12)   NOT NULL,
    token               CHAR(43)      NOT NULL,
    acknowledged_at     DATETIME      NULL,
    arrived_at          DATETIME      NULL,
    feedback            VARCHAR(1000) NULL,
    feedback_light      VARCHAR(5)    NULL,
    created_at          DATETIME      NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (id),
    UNIQUE KEY uq_ack_token (token),
    UNIQUE KEY uq_ack_booking_role (booking_id, role)
) DEFAULT CHARSET=utf8mb4;