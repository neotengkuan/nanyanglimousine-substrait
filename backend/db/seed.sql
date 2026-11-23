-- Starter rows for NON-PRODUCTION environments only (production is never seeded).
-- Re-runnable: ON DUPLICATE KEY UPDATE on the unique reference.
-- Fictional demo bookings so the dispatch board is not empty on first look.
-- Vehicle keys, service types and fares match knowledge.json.

INSERT INTO bookings (
    reference, customer_name, customer_email, customer_phone,
    vehicle_key, service_type, hours, pickup_at, pickup_location, dropoff_location,
    passengers, large_luggage, small_luggage, flight_number,
    cross_border, meet_and_greet, infant_seat, booster_seat, bicycle_rack, card_payment,
    notes, status, quoted_total_cents, currency, driver_name
) VALUES
('NL-DEMO01', 'Amelia Tan', 'amelia.tan@example.com', '+65 9123 4001',
 'toyota_alphard_vellfire', 'point_to_point', 0, CONCAT(CURDATE(), ' 18:30:00'),
 'Marina Bay Sands, Tower 3 lobby', 'Raffles Hotel',
 2, 2, 0, NULL, 0, 0, 0, 0, 0, 0, NULL, 'pending', 8500, 'SGD', NULL),
('NL-DEMO02', 'James Lim', 'james.lim@example.com', '+65 9123 4002',
 'mercedes_v_series', 'airport_arrival', 0, CONCAT(CURDATE() + INTERVAL 1 DAY, ' 05:00:00'),
 'Orchard Residences', 'Changi Airport Terminal 1',
 2, 3, 0, 'SQ318', 0, 1, 0, 0, 0, 0, 'Meeting at arrivals', 'confirmed', 11500, 'SGD', 'Ravi Kumar'),
('NL-DEMO03', 'Priya Nair', 'priya.nair@example.com', '+65 9123 4003',
 'toyota_alphard_vellfire', 'hourly_charter', 5.0, CONCAT(CURDATE(), ' 13:00:00'),
 'Sentosa Cove', 'Singapore Changi Airport T3',
 5, 4, 2, NULL, 0, 0, 1, 1, 0, 0, 'Two child seats required', 'in_progress', 40000, 'SGD', 'Daniel Ong'),
('NL-DEMO04', 'Marcus Wong', 'marcus.wong@example.com', '+65 9123 4004',
 'mercedes_v_series', 'point_to_point', 0, CONCAT(CURDATE() - INTERVAL 1 DAY, ' 09:00:00'),
 'Botanic Gardens', 'Genting Highlands',
 6, 4, 2, NULL, 1, 0, 0, 0, 1, 0, 'Corporate offsite with golf bags', 'completed', 22000, 'SGD', 'Alice Chua')
-- Refresh the demo rows when this file changes, so a revised seed actually replaces the
-- previous demo data instead of leaving stale fares in place.
ON DUPLICATE KEY UPDATE
    vehicle_key = VALUES(vehicle_key),
    service_type = VALUES(service_type),
    hours = VALUES(hours),
    pickup_at = VALUES(pickup_at),
    pickup_location = VALUES(pickup_location),
    dropoff_location = VALUES(dropoff_location),
    passengers = VALUES(passengers),
    large_luggage = VALUES(large_luggage),
    small_luggage = VALUES(small_luggage),
    flight_number = VALUES(flight_number),
    cross_border = VALUES(cross_border),
    meet_and_greet = VALUES(meet_and_greet),
    infant_seat = VALUES(infant_seat),
    booster_seat = VALUES(booster_seat),
    bicycle_rack = VALUES(bicycle_rack),
    card_payment = VALUES(card_payment),
    notes = VALUES(notes),
    status = VALUES(status),
    quoted_total_cents = VALUES(quoted_total_cents),
    driver_name = VALUES(driver_name);