USE hotel_reservation_db;

-- Check the stored procedure using a stay relative to the current date.
CALL sp_search_available_rooms(
  DATE_ADD(CURRENT_DATE, INTERVAL 20 DAY),
  DATE_ADD(CURRENT_DATE, INTERVAL 22 DAY),
  2
);

-- Commit a read-only locking transaction after inspecting a sample reservation.
START TRANSACTION;
SELECT reservation_id, booking_status
FROM reservations
WHERE reservation_id = 1
FOR UPDATE;
COMMIT;

-- Trigger verification. Sample reservation 1 is used by sample_data.sql.
-- All status and room changes are rolled back at the end of this block.
SET @test_reservation_id = 1;
SET @test_room_id = (
  SELECT room_id
  FROM reservations
  WHERE reservation_id = @test_reservation_id
);

START TRANSACTION;

UPDATE reservations
SET booking_status = 'Pending'
WHERE reservation_id = @test_reservation_id;

UPDATE reservations
SET booking_status = 'Confirmed'
WHERE reservation_id = @test_reservation_id;

SELECT 'Confirmed should set Reserved' AS check_description, status
FROM rooms
WHERE room_id = @test_room_id;

UPDATE reservations
SET booking_status = 'Checked-In'
WHERE reservation_id = @test_reservation_id;

SELECT 'Checked-In should set Occupied' AS check_description, status
FROM rooms
WHERE room_id = @test_room_id;

UPDATE reservations
SET booking_status = 'Checked-Out'
WHERE reservation_id = @test_reservation_id;

SELECT 'Checked-Out should set Available' AS check_description, status
FROM rooms
WHERE room_id = @test_room_id;

UPDATE reservations
SET booking_status = 'Confirmed'
WHERE reservation_id = @test_reservation_id;

UPDATE reservations
SET booking_status = 'Cancelled'
WHERE reservation_id = @test_reservation_id;

SELECT 'Cancelled should set Available' AS check_description, status
FROM rooms
WHERE room_id = @test_room_id;

ROLLBACK;

-- Confirm the trigger test left the sample reservation and room unchanged.
SELECT rs.reservation_id, rs.booking_status, rm.room_number, rm.status AS room_status
FROM reservations AS rs
INNER JOIN rooms AS rm ON rm.room_id = rs.room_id
WHERE rs.reservation_id = @test_reservation_id;

-- Locking read used by the booking transaction. This block makes no changes.
-- For a two-session lock check, run START TRANSACTION and the room SELECT in one
-- Workbench tab and leave it open; the same SELECT in a second tab waits until
-- the first tab commits or rolls back.
SET @probe_check_in = DATE_ADD(CURRENT_DATE, INTERVAL 20 DAY);
SET @probe_check_out = DATE_ADD(CURRENT_DATE, INTERVAL 22 DAY);

START TRANSACTION;

SELECT room_id, room_number, status
FROM rooms
WHERE room_id = @test_room_id
FOR UPDATE;

SELECT reservation_id
FROM reservations
WHERE room_id = @test_room_id
  AND booking_status IN ('Pending', 'Confirmed', 'Checked-In')
  AND check_in_date < @probe_check_out
  AND check_out_date > @probe_check_in
LIMIT 1
FOR UPDATE;

ROLLBACK;
