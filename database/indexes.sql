USE hotel_reservation_db;

CREATE INDEX idx_rooms_type_status
  ON rooms (type_id, status);

CREATE INDEX idx_reservations_room_dates_status
  ON reservations (room_id, booking_status, check_in_date, check_out_date);

CREATE INDEX idx_reservations_guest_created
  ON reservations (guest_id, created_at);

CREATE INDEX idx_reservations_arrivals
  ON reservations (check_in_date, booking_status);

CREATE INDEX idx_reservations_departures
  ON reservations (check_out_date, booking_status);

CREATE INDEX idx_payments_reservation_date
  ON payments (reservation_id, payment_date);

CREATE INDEX idx_payments_status_date
  ON payments (payment_status, payment_date);
