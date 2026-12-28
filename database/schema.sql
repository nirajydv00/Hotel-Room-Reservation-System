CREATE DATABASE IF NOT EXISTS hotel_reservation_db
  CHARACTER SET utf8mb4
  COLLATE utf8mb4_0900_ai_ci;

USE hotel_reservation_db;

CREATE TABLE IF NOT EXISTS users (
  user_id INT UNSIGNED NOT NULL AUTO_INCREMENT,
  full_name VARCHAR(120) NOT NULL,
  email VARCHAR(254) NOT NULL,
  password_hash VARCHAR(255) NOT NULL,
  phone VARCHAR(20) NOT NULL,
  role ENUM('Admin', 'Receptionist', 'Guest') NOT NULL,
  city VARCHAR(100) NOT NULL,
  created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (user_id),
  CONSTRAINT uq_users_email UNIQUE (email)
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS guests (
  guest_id INT UNSIGNED NOT NULL AUTO_INCREMENT,
  user_id INT UNSIGNED NOT NULL,
  id_proof_type ENUM('Passport', 'National ID', 'Driver License', 'Other') NOT NULL,
  id_proof_number VARCHAR(80) NOT NULL,
  age TINYINT UNSIGNED NOT NULL,
  nationality VARCHAR(80) NOT NULL,
  address VARCHAR(500) NOT NULL,
  loyalty_tier ENUM('Standard', 'Silver', 'Gold', 'Platinum') NOT NULL DEFAULT 'Standard',
  PRIMARY KEY (guest_id),
  CONSTRAINT uq_guests_user UNIQUE (user_id),
  CONSTRAINT uq_guests_id_proof UNIQUE (id_proof_number),
  CONSTRAINT chk_guests_age CHECK (age BETWEEN 0 AND 120),
  CONSTRAINT fk_guests_user FOREIGN KEY (user_id)
    REFERENCES users (user_id)
    ON UPDATE RESTRICT
    ON DELETE RESTRICT
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS room_types (
  type_id INT UNSIGNED NOT NULL AUTO_INCREMENT,
  type_name VARCHAR(80) NOT NULL,
  description VARCHAR(1000) NOT NULL,
  base_tariff DECIMAL(10, 2) NOT NULL,
  max_occupancy TINYINT UNSIGNED NOT NULL,
  amenities VARCHAR(1000) NOT NULL,
  PRIMARY KEY (type_id),
  CONSTRAINT uq_room_types_name UNIQUE (type_name),
  CONSTRAINT chk_room_types_tariff CHECK (base_tariff > 0),
  CONSTRAINT chk_room_types_occupancy CHECK (max_occupancy BETWEEN 1 AND 20)
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS rooms (
  room_id INT UNSIGNED NOT NULL AUTO_INCREMENT,
  room_number VARCHAR(10) NOT NULL,
  type_id INT UNSIGNED NOT NULL,
  floor_number SMALLINT NOT NULL,
  status ENUM('Available', 'Reserved', 'Occupied', 'Maintenance') NOT NULL DEFAULT 'Available',
  last_updated TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (room_id),
  CONSTRAINT uq_rooms_number UNIQUE (room_number),
  CONSTRAINT fk_rooms_type FOREIGN KEY (type_id)
    REFERENCES room_types (type_id)
    ON UPDATE RESTRICT
    ON DELETE RESTRICT
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS reservations (
  reservation_id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  guest_id INT UNSIGNED NOT NULL,
  room_id INT UNSIGNED NOT NULL,
  check_in_date DATE NOT NULL,
  check_out_date DATE NOT NULL,
  num_guests TINYINT UNSIGNED NOT NULL,
  total_amount DECIMAL(12, 2) NOT NULL,
  booking_status ENUM('Pending', 'Confirmed', 'Checked-In', 'Checked-Out', 'Cancelled')
    NOT NULL DEFAULT 'Pending',
  created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (reservation_id),
  CONSTRAINT chk_reservations_dates CHECK (check_out_date > check_in_date),
  CONSTRAINT chk_reservations_num_guests CHECK (num_guests BETWEEN 1 AND 20),
  CONSTRAINT chk_reservations_total CHECK (total_amount >= 0),
  CONSTRAINT fk_reservations_guest FOREIGN KEY (guest_id)
    REFERENCES guests (guest_id)
    ON UPDATE RESTRICT
    ON DELETE RESTRICT,
  CONSTRAINT fk_reservations_room FOREIGN KEY (room_id)
    REFERENCES rooms (room_id)
    ON UPDATE RESTRICT
    ON DELETE RESTRICT
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS payments (
  payment_id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  reservation_id BIGINT UNSIGNED NOT NULL,
  processed_by INT UNSIGNED NOT NULL,
  amount_paid DECIMAL(12, 2) NOT NULL,
  payment_method ENUM('Cash', 'Card', 'UPI', 'Bank Transfer', 'Online') NOT NULL,
  payment_status ENUM('Pending', 'Completed', 'Failed', 'Refunded') NOT NULL DEFAULT 'Pending',
  transaction_ref VARCHAR(100) NOT NULL,
  payment_date TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (payment_id),
  CONSTRAINT uq_payments_transaction_ref UNIQUE (transaction_ref),
  CONSTRAINT chk_payments_amount CHECK (amount_paid > 0),
  CONSTRAINT fk_payments_reservation FOREIGN KEY (reservation_id)
    REFERENCES reservations (reservation_id)
    ON UPDATE RESTRICT
    ON DELETE RESTRICT,
  CONSTRAINT fk_payments_processed_by FOREIGN KEY (processed_by)
    REFERENCES users (user_id)
    ON UPDATE RESTRICT
    ON DELETE RESTRICT
) ENGINE=InnoDB;
