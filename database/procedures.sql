USE hotel_reservation_db;

DROP PROCEDURE IF EXISTS sp_search_available_rooms;

DELIMITER //
CREATE PROCEDURE sp_search_available_rooms(
  IN p_check_in_date DATE,
  IN p_check_out_date DATE,
  IN p_min_guest_capacity TINYINT UNSIGNED
)
BEGIN
  IF p_check_in_date IS NULL
     OR p_check_out_date IS NULL
     OR p_check_out_date <= p_check_in_date THEN
    SIGNAL SQLSTATE '45000'
      SET MESSAGE_TEXT = 'Check-out date must be later than check-in date.';
  END IF;

  IF p_min_guest_capacity IS NULL OR p_min_guest_capacity < 1 THEN
    SIGNAL SQLSTATE '45000'
      SET MESSAGE_TEXT = 'Minimum guest capacity must be at least 1.';
  END IF;

  SELECT
    rm.room_id,
    rm.room_number,
    rt.type_name,
    rt.base_tariff,
    rt.max_occupancy,
    DATEDIFF(p_check_out_date, p_check_in_date) AS number_of_nights,
    CAST(
      rt.base_tariff * DATEDIFF(p_check_out_date, p_check_in_date)
      AS DECIMAL(12, 2)
    ) AS estimated_total_price
  FROM rooms AS rm
  INNER JOIN room_types AS rt ON rt.type_id = rm.type_id
  WHERE rm.status <> 'Maintenance'
    AND rt.max_occupancy >= p_min_guest_capacity
    AND NOT EXISTS (
      SELECT 1
      FROM reservations AS rs
      WHERE rs.room_id = rm.room_id
        AND rs.booking_status IN ('Pending', 'Confirmed', 'Checked-In')
        AND rs.check_in_date < p_check_out_date
        AND rs.check_out_date > p_check_in_date
    )
  ORDER BY rt.base_tariff, rm.room_number;
END//
DELIMITER ;
