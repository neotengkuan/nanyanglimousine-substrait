-- Customer memory for the AI booking chat, plus the email relaxation it needs.
--
-- One logical change per statement: OceanBase rejects combined multi-clause ALTERs.

-- A chat booking is confirmed on name, phone and pickup. Email was required when the
-- form was the only way in, so it becomes optional rather than being invented by the
-- assistant.
ALTER TABLE bookings MODIFY COLUMN customer_email VARCHAR(254) NULL;

-- Keyed by phone number: the number the customer gives is the identifier a returning
-- customer is recognised by. Nothing is stored here until the customer agrees.
CREATE TABLE customer_memory (
    phone              VARCHAR(40)  NOT NULL,
    customer_name      VARCHAR(120) NULL,
    usual_pickup       VARCHAR(255) NULL,
    preferred_vehicle  VARCHAR(32)  NULL,
    consent_at         DATETIME     NOT NULL,
    created_at         DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at         DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    PRIMARY KEY (phone)
) DEFAULT CHARSET=utf8mb4;