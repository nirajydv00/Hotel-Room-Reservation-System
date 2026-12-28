USE hotel_reservation_db;

-- Safe DML demonstration. Run this block together; ROLLBACK leaves no changes.
START TRANSACTION;

INSERT INTO rooms (room_number, type_id, floor_number, status)
SELECT 'DEMO-TMP', rt.type_id, 0, 'Available'
FROM room_types AS rt
WHERE NOT EXISTS (
  SELECT 1 FROM rooms WHERE room_number = 'DEMO-TMP'
)
ORDER BY rt.type_id
LIMIT 1;

SELECT room_id, room_number, status
FROM rooms
WHERE room_number = 'DEMO-TMP';

UPDATE rooms
SET status = 'Maintenance'
WHERE room_number = 'DEMO-TMP';

DELETE FROM rooms
WHERE room_number = 'DEMO-TMP';

ROLLBACK;

-- Basic SELECT, ORDER BY, and filters.
SELECT room_id, room_number, floor_number, status
FROM rooms
WHERE status = 'Available'
ORDER BY floor_number, room_number;

-- INNER JOIN: reservation, guest, room, and room type details.
SELECT
  rs.reservation_id,
  u.full_name AS guest_name,
  rm.room_number,
  rt.type_name,
  rs.check_in_date,
  rs.check_out_date,
  rs.booking_status,
  rs.total_amount
FROM reservations AS rs
INNER JOIN guests AS g ON g.guest_id = rs.guest_id
INNER JOIN users AS u ON u.user_id = g.user_id
INNER JOIN rooms AS rm ON rm.room_id = rs.room_id
INNER JOIN room_types AS rt ON rt.type_id = rm.type_id
ORDER BY rs.created_at DESC;

-- LEFT JOIN: include guests who have not made a reservation.
SELECT
  g.guest_id,
  u.full_name,
  COUNT(rs.reservation_id) AS reservation_count
FROM guests AS g
INNER JOIN users AS u ON u.user_id = g.user_id
LEFT JOIN reservations AS rs ON rs.guest_id = g.guest_id
GROUP BY g.guest_id, u.full_name
ORDER BY u.full_name;

-- Subquery: room types priced above the average tariff.
SELECT type_name, base_tariff
FROM room_types
WHERE base_tariff > (SELECT AVG(base_tariff) FROM room_types)
ORDER BY base_tariff DESC;

-- Correlated subquery: guests with at least one reservation.
SELECT g.guest_id, u.full_name
FROM guests AS g
INNER JOIN users AS u ON u.user_id = g.user_id
WHERE EXISTS (
  SELECT 1
  FROM reservations AS rs
  WHERE rs.guest_id = g.guest_id
);

-- Aggregate, GROUP BY, and HAVING: completed revenue by room type.
SELECT
  rt.type_name,
  COUNT(DISTINCT rs.reservation_id) AS reservation_count,
  COALESCE(SUM(p.amount_paid), 0) AS completed_revenue
FROM room_types AS rt
INNER JOIN rooms AS rm ON rm.type_id = rt.type_id
LEFT JOIN reservations AS rs ON rs.room_id = rm.room_id
LEFT JOIN payments AS p
  ON p.reservation_id = rs.reservation_id
  AND p.payment_status = 'Completed'
GROUP BY rt.type_id, rt.type_name
HAVING COUNT(DISTINCT rs.reservation_id) > 0
ORDER BY completed_revenue DESC;

-- EXPLAIN: inspect the index use for the room-overlap search.
EXPLAIN
SELECT rm.room_id, rm.room_number
FROM rooms AS rm
WHERE rm.status <> 'Maintenance'
  AND NOT EXISTS (
    SELECT 1
    FROM reservations AS rs
    WHERE rs.room_id = rm.room_id
      AND rs.booking_status IN ('Pending', 'Confirmed', 'Checked-In')
      AND rs.check_in_date < '2030-01-10'
      AND rs.check_out_date > '2030-01-01'
  );
