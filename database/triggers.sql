USE hotel_reservation_db;

DROP TRIGGER IF EXISTS trg_after_reservation_status_update;

DELIMITER //
CREATE TRIGGER trg_after_reservation_status_update
AFTER UPDATE ON reservations
FOR EACH ROW
BEGIN
  IF NEW.booking_status <> OLD.booking_status THEN
    IF NEW.booking_status = 'Checked-In' THEN
      UPDATE rooms SET status = 'Occupied' WHERE room_id = NEW.room_id;
    ELSEIF NEW.booking_status = 'Checked-Out' OR NEW.booking_status = 'Cancelled' THEN
      UPDATE rooms SET status = 'Available' WHERE room_id = NEW.room_id;
    ELSEIF NEW.booking_status = 'Confirmed' THEN
      UPDATE rooms SET status = 'Reserved' WHERE room_id = NEW.room_id;
    END IF;
  END IF;
END//
DELIMITER ;
