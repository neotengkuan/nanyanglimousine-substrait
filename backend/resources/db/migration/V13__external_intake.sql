-- Bookings that arrive from the website's AI chat (see backend/intake.py).
-- external_ref holds the chat's own booking ID (LBS-...), so the same booking can be matched
-- across this database, Dataverse and DynamoDB. It is unique: sending one ID twice creates one row.
ALTER TABLE bookings
    ADD COLUMN external_ref       VARCHAR(40)  NULL,
    ADD COLUMN source             VARCHAR(60)  NULL,
    ADD COLUMN second_destination VARCHAR(255) NULL,
    ADD COLUMN third_destination  VARCHAR(255) NULL,
    ADD COLUMN wechat_id          VARCHAR(80)  NULL,
    ADD COLUMN charge_lines_json  TEXT         NULL;

CREATE UNIQUE INDEX uq_bookings_external_ref ON bookings (external_ref);
