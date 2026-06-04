-- =========================================================
-- GADA ELECTRONICS RETAIL STORE - DATABASE DUMP
-- Target DBMS: PostgreSQL (v15+) / Neon Cloud
-- Advanced DBMS Concepts Included: Relational Integrity, 
-- B-Tree Indexing, Virtual Views, PL/pgSQL Triggers
-- =========================================================

-- Clean up any existing objects to ensure a fresh, conflict-free build
DROP VIEW IF EXISTS Product_Stock_Status CASCADE;
DROP TRIGGER IF EXISTS trg_sync_warehouse_stock ON Warehouse;
DROP FUNCTION IF EXISTS sync_product_quantity();
DROP TABLE IF EXISTS Orders CASCADE;
DROP TABLE IF EXISTS Payment CASCADE;
DROP TABLE IF EXISTS Cart CASCADE;
DROP TABLE IF EXISTS Warehouse CASCADE;
DROP TABLE IF EXISTS Product CASCADE;
DROP TABLE IF EXISTS Address CASCADE;
DROP TABLE IF EXISTS Customer CASCADE;
DROP TABLE IF EXISTS Categories CASCADE;

-- =========================================================
-- STEP 1: PHYSICAL SCHEMA TABLE DEFINITIONS (DDL)
-- =========================================================

-- 1. Create Categories Table
CREATE TABLE Categories (
    Category VARCHAR(100) PRIMARY KEY
);

-- 2. Create Customer Table
CREATE TABLE Customer (
    Customer_ID VARCHAR(20) PRIMARY KEY,
    Name VARCHAR(100) NOT NULL,
    Email VARCHAR(150) UNIQUE NOT NULL,
    PhoneNo VARCHAR(20) UNIQUE NOT NULL,
    Password VARCHAR(255) NOT NULL,
    Current_Address_ID VARCHAR(20)
);

-- 3. Create Address Table
CREATE TABLE Address (
    Address_ID VARCHAR(20) PRIMARY KEY,
    Customer_ID VARCHAR(20) REFERENCES Customer(Customer_ID) ON DELETE CASCADE,
    Street_Name VARCHAR(255) NOT NULL,
    Flat_No VARCHAR(50),
    City VARCHAR(100) NOT NULL,
    State VARCHAR(100) NOT NULL,
    Pincode VARCHAR(20) NOT NULL
);

-- Link Foreign Key Constraint on Customer back to Address table
ALTER TABLE Customer 
ADD CONSTRAINT fk_current_address 
FOREIGN KEY (Current_Address_ID) REFERENCES Address(Address_ID) ON DELETE SET NULL;

-- 4. Create Product Table
CREATE TABLE Product (
    Product_ID BIGSERIAL PRIMARY KEY,
    Manufacturer VARCHAR(100) NOT NULL,
    Name VARCHAR(150) NOT NULL,
    Price DECIMAL(12, 2) NOT NULL CHECK (Price >= 0),
    Category VARCHAR(100) REFERENCES Categories(Category) ON DELETE SET NULL,
    ImgURL TEXT,
    Description TEXT,
    Quantity INT NOT NULL DEFAULT 0 CHECK (Quantity >= 0),
    Discount DECIMAL(5, 2) DEFAULT 0.00 CHECK (Discount BETWEEN 0 AND 100)
);

-- 5. Create Warehouse Table
CREATE TABLE Warehouse (
    Warehouse_ID BIGSERIAL PRIMARY KEY,
    Pincode VARCHAR(20) NOT NULL,
    Product_ID INT REFERENCES Product(Product_ID) ON DELETE CASCADE,
    Warehouse_Quantity INT NOT NULL DEFAULT 0 CHECK (Warehouse_Quantity >= 0)
);

-- 6. Create Cart Table
CREATE TABLE Cart (
    Cart_ID VARCHAR(50),
    Customer_ID VARCHAR(20) REFERENCES Customer(Customer_ID) ON DELETE CASCADE,
    Product_ID INT REFERENCES Product(Product_ID) ON DELETE CASCADE,
    Price DECIMAL(12, 2) NOT NULL,
    Offer DECIMAL(12, 2) NOT NULL,
    Quantity INT NOT NULL CHECK (Quantity > 0),
    PRIMARY KEY (Cart_ID, Customer_ID, Product_ID)
);

-- 7. Create Payment Table
CREATE TABLE Payment (
    Payment_ID VARCHAR(50) PRIMARY KEY,
    Customer_ID VARCHAR(20) REFERENCES Customer(Customer_ID) ON DELETE CASCADE,
    Cart_ID VARCHAR(50) NOT NULL,
    Status VARCHAR(20) DEFAULT 'Pending' CHECK (Status IN ('Pending', 'Completed', 'Failed'))
);

-- 8. Create Orders Table
CREATE TABLE Orders (
    Order_ID VARCHAR(50),
    Customer_ID VARCHAR(20) REFERENCES Customer(Customer_ID) ON DELETE CASCADE,
    Payment_ID VARCHAR(50) REFERENCES Payment(Payment_ID) ON DELETE SET NULL,
    Product_ID INT REFERENCES Product(Product_ID) ON DELETE CASCADE,
    Quantity INT NOT NULL CHECK (Quantity > 0),
    Order_Placed_At TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (Order_ID, Product_ID)
);

-- =========================================================
-- STEP 2: ADVANCED DBMS FEATURES & OPTIMIZATIONS
-- =========================================================

-- Advanced Concept 1: Structural Performance Tuning (B-Tree Indexes)
CREATE INDEX idx_customer_email ON Customer(Email);
CREATE INDEX idx_warehouse_lookup ON Warehouse(Pincode, Product_ID);

-- Advanced Concept 2: Non-Materialized Virtual View for Stock Reports
CREATE OR REPLACE VIEW Product_Stock_Status AS
SELECT 
    p.Product_ID,
    p.Name AS Product_Name,
    p.Manufacturer,
    p.Price,
    p.Category,
    COALESCE(SUM(w.Warehouse_Quantity), 0) AS Total_Cloud_Stock
FROM Product p
LEFT JOIN Warehouse w ON p.Product_ID = w.Product_ID
GROUP BY p.Product_ID, p.Name, p.Manufacturer, p.Price, p.Category;

-- Advanced Concept 3: Procedural Trigger Function (Automates Cross-Table Synchronization)
CREATE OR REPLACE FUNCTION sync_product_quantity()
RETURNS TRIGGER AS $$
BEGIN
    UPDATE Product
    SET Quantity = (
        SELECT COALESCE(SUM(Warehouse_Quantity), 0)
        FROM Warehouse
        WHERE Product_ID = NEW.Product_ID
    )
    WHERE Product_ID = NEW.Product_ID;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

-- Bind Trigger Automation to execute on mutations of Warehouse Inventories
CREATE OR REPLACE TRIGGER trg_sync_warehouse_stock
AFTER INSERT OR UPDATE OR DELETE ON Warehouse
FOR EACH ROW
EXECUTE FUNCTION sync_product_quantity();

-- =========================================================
-- STEP 3: SEED/SAMPLE DATA PACK (FOR TESTING & DEMO)
-- =========================================================
INSERT INTO Categories (Category) VALUES ('Electronics'), ('Home Appliances'), ('Smartphones');

INSERT INTO Product (Product_ID, Manufacturer, Name, Price, Category, Description, Quantity, Discount) 
VALUES 
(1, 'Gada Corp', 'Jethalal Special TV', 49999.00, 'Electronics', 'Premium OLED Television set.', 0, 10.00),
(2, 'Nattu Electronics', 'Baga Blender 3000', 2500.00, 'Home Appliances', 'High power kitchen food blender.', 0, 5.00);

-- Inserting warehouse values automatically triggers our trigger function to update Product tables!
INSERT INTO Warehouse (Pincode, Product_ID, Warehouse_Quantity) 
VALUES 
('400001', 1, 30), 
('400002', 1, 20),
('400001', 2, 15);

-- Reset autoincrement sequence targets so fresh browser items don't collide
ALTER SEQUENCE product_product_id_seq RESTART WITH 3;
ALTER SEQUENCE warehouse_warehouse_id_seq RESTART WITH 4;