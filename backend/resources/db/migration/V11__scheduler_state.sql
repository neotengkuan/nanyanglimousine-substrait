-- Small durable key/value store for state that must outlive the container.
--
-- The acknowledgement check now runs from outside (an EventBridge-style POST every five
-- minutes) as well as from the page. "Last run by scheduler" has to survive a restart and
-- be readable by any replica, so it cannot live in a Python module variable the way the
-- page's own last-check timestamp does — that one is per process and says so.
--
-- Deliberately one generic table rather than a column on something already busy: this is
-- operational state, not business data, and it should not need a migration per fact.
--
-- `updated_at` is maintained by the database's own clock, which the app's service-hour
-- arithmetic already treats as the authority for row times.

CREATE TABLE app_state (
    state_key  VARCHAR(64)  NOT NULL,
    value      VARCHAR(500) NOT NULL,
    updated_at DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    PRIMARY KEY (state_key)
) DEFAULT CHARSET=utf8mb4;