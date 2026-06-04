from flask import Flask, render_template, request, redirect, url_for, flash, session
import bcrypt
import psycopg2
from psycopg2.extras import RealDictCursor
from psycopg2 import Error as PostgreSQLError
import random
import string
import json
import os
from datetime import datetime

app = Flask(__name__)
app.secret_key = 'your_secret_key'

basedir = os.path.abspath(os.path.dirname(__file__))
config_path = os.path.join(basedir, 'config.json')

ALLOWED_ROUTES_WITHOUT_ADDRESS = ['login', 'signup', 'select_address', 'logout','addresses', 'static']

@app.errorhandler(500)
def internal_error(error):
    return render_template('error.html', error_message="Internal server error.", back_url=url_for('index'))

@app.errorhandler(404)
def not_found(error):
    return render_template('error.html', error_message="Page not found.", back_url=url_for('index'))


def postgres_connection():
    if not os.path.exists(config_path):
        raise FileNotFoundError(f"CRITICAL ERROR: config.json was not found at {config_path}. Please create it!")
        
    with open(config_path, "r") as file:
        data = json.load(file)

    # Validation check to catch config key mismatches before it breaks the app
    required_keys = ['db_host', 'db_user', 'db_password', 'db_name', 'db_port']
    for key in required_keys:
        if key not in data:
            raise KeyError(f"CRITICAL CONFIG ERROR: The key '{key}' is missing from your config.json file! Please verify spelling.")

    conn = psycopg2.connect(
        host=data['db_host'],
        user=data['db_user'],
        password=data['db_password'],
        database=data['db_name'],
        port=data['db_port']
    )
    return conn

def encrypt_password(password):
    return bcrypt.hashpw(password.encode(), bcrypt.gensalt(rounds=15))

def generate_customer_id(length=6):
    characters = "".join(set(string.ascii_letters.upper())) + string.digits
    return ''.join(random.choice(characters).capitalize() for _ in range(length))

def insert_new_cart_and_payment(cursor, cart_id, customer_id):
    """Inserts a pending payment into the database."""
    payment_id = 'PAY' + ''.join(random.choices(string.ascii_uppercase + string.digits, k=10))
    cursor.execute(
        "INSERT INTO Payment (Payment_ID, Customer_ID, Cart_ID, Status) VALUES (%s, %s, %s, 'Pending')", 
        (payment_id, customer_id, cart_id)
    )

def find_nearest_warehouse(customer_address_id):
    conn = None
    cursor = None
    try:
        conn = postgres_connection()
        cursor = conn.cursor(cursor_factory=RealDictCursor)

        cursor.execute("SELECT Pincode FROM Address WHERE Address_ID = %s", (customer_address_id,))
        customer_result = cursor.fetchone()
        if not customer_result:  
            return None
        customer_pincode = customer_result['pincode']

        cursor.execute("SELECT DISTINCT Pincode FROM Warehouse")
        warehouses = cursor.fetchall()

        if not warehouses:  
            return None

        nearest_warehouse_pin = min(warehouses, key=lambda x: abs(int(x['pincode']) - int(customer_pincode)))['pincode']
        return nearest_warehouse_pin
    except Exception as e:
        print("Error in find_nearest_warehouse:", e)
        return None
    finally:
        if cursor: cursor.close()
        if conn: conn.close()


# Signup Route
@app.route('/signup', methods=['GET', 'POST'])
def register():
    if 'customer_id' in session:
        return redirect(url_for('index'))
    
    if request.method == 'GET':
        return render_template('signup.html')

    if request.method == 'POST':
        name = request.form['name']
        email = request.form['email']
        phone = request.form['phone']
        password = request.form['password']
        confirm_password = request.form['confirm-password']

        if password != confirm_password:
            flash('Passwords do not match!', 'error')
            return redirect(url_for('register'))

        password = encrypt_password(password).decode()
        Customer_ID = generate_customer_id()

        conn = None
        cursor = None
        try:
            conn = postgres_connection()
            cursor = conn.cursor()
            
            cursor.execute("LOCK TABLE Customer IN EXCLUSIVE MODE;")
            cursor.execute("LOCK TABLE Payment IN EXCLUSIVE MODE;")
            
            cursor.execute(
                "INSERT INTO Customer (Customer_ID, Name, Email, PhoneNo, Password) VALUES (%s, %s, %s, %s, %s)",
                (Customer_ID, name, email, phone, password)
            )
            
            new_cart_id = generate_cart_id()
            insert_new_cart_and_payment(cursor, new_cart_id, Customer_ID)
            
            conn.commit()
            
            session['customer_id'] = Customer_ID
            session['cart_id'] = new_cart_id
            session['cart_count'] = 0
            session['cart'] = {}
            
            flash('Registration successful!', 'success')
            return redirect(url_for('index'))
        
        except PostgreSQLError as e:
            if conn: conn.rollback()
            if e.pgcode == '23505':
                error_message = "An account with this email or phone number already exists."
            else:
                print(e)
                error_message = "An unexpected error occurred. Please try again later."
            return render_template('error.html', error_message=error_message, back_url=url_for('register'))
        except Exception as e:
            print("General registration exception:", e)
            return render_template('error.html', error_message=str(e), back_url=url_for('register'))
        finally:
            if cursor: cursor.close()
            if conn: conn.close()

# Login Route 
@app.route('/login', methods=['GET', 'POST'])
def login():
    if 'customer_id' in session:
        return redirect(url_for('index'))
    
    if request.method == 'GET':
        return render_template('login.html')

    if request.method == 'POST':
        email = request.form['email']
        password = request.form['password']

        conn = None
        cursor = None
        try:
            conn = postgres_connection()
            cursor = conn.cursor(cursor_factory=RealDictCursor)
            
            cursor.execute("SELECT * FROM Customer WHERE Email = %s", (email,))
            user = cursor.fetchone()

            if user and bcrypt.checkpw(password.encode(), user['password'].encode()):
                session['customer_id'] = user['customer_id']
                
                if user['current_address_id']:
                    session['selected_address_id'] = user['current_address_id']
                    nearest_warehouse_id = find_nearest_warehouse(session['selected_address_id'])
                    session['nearest_warehouse_id'] = nearest_warehouse_id
                else:
                    if cursor: cursor.close()
                    if conn: conn.close()
                    return redirect(url_for('addresses'))
                
                cursor.execute("SELECT Cart_ID FROM Payment WHERE Customer_ID = %s AND Status = 'Pending'", (user['customer_id'],))
                payment = cursor.fetchone()

                if payment:
                    session['cart_id'] = payment['cart_id']
                    cursor.execute("""
                        SELECT Product_ID, SUM(Quantity) AS Quantity 
                        FROM Cart 
                        WHERE Customer_ID = %s 
                        GROUP BY Product_ID
                    """, (user['customer_id'],))
                    cart_items = cursor.fetchall()

                    if cart_items:
                        session_cart = {str(item['product_id']): item['quantity'] for item in cart_items}
                        session['cart'] = session_cart
                        session['cart_count'] = sum(item['quantity'] for item in cart_items)
                    else:
                        session['cart'] = {}
                        session['cart_count'] = 0
                else:
                    new_cart_id = generate_cart_id()
                    insert_new_cart_and_payment(cursor, new_cart_id, user['customer_id'])
                    session['cart_id'] = new_cart_id
                    session['cart_count'] = 0

                conn.commit()
                return redirect(url_for('index'))
            else:
                flash('Invalid email or password', 'error')
                return redirect(url_for('login'))
        
        except PostgreSQLError as e:
            print("PostgreSQL Error:", e)  
            if conn: conn.rollback()
            flash('An error occurred. Please try again.', 'error')
            return redirect(url_for('login'))
        except Exception as e:
            print("General login exception:", e)
            flash(f"Error: {e}", 'error')
            return redirect(url_for('login'))
        finally:
            if cursor: cursor.close()
            if conn: conn.close()

# Logout Route
@app.route('/logout')
def logout():
    if 'customer_id' in session:
        session.clear()
    return redirect(url_for('index'))

# Forgot Password Route
@app.route('/forgot-password', methods=['GET', 'POST'])
def forgot_password():
    if request.method == 'GET':
        return render_template('forgot_password.html')

    if request.method == 'POST':
        email = request.form['email']

        conn = None
        cursor = None
        try:
            conn = postgres_connection()
            cursor = conn.cursor(cursor_factory=RealDictCursor)
            cursor.execute("SELECT Customer_ID, Name, Email FROM Customer WHERE Email = %s", (email,))
            user_data = cursor.fetchone()
            
            if user_data:
                token = generate_password_reset_token(user_data['email'])
                send_password_reset_email(user_data['email'], token)
                flash('Password reset instructions have been sent to your email.', 'success')
                return redirect(url_for('login'))
            else:
                flash('Email not found. Please try again.', 'error')
                return redirect(url_for('forgot_password'))
        finally:
            if cursor: cursor.close()
            if conn: conn.close()

# Password Reset Route
@app.route('/reset-password/<token>', methods=['GET', 'POST'])
def reset_password(token):
    if request.method == 'GET':
        return render_template('reset_password.html', token=token)

    if request.method == 'POST':
        password = request.form['password']
        confirm_password = request.form['confirm-password']

        if password != confirm_password:
            flash('Passwords do not match!', 'error')
            return redirect(url_for('reset_password', token=token))

        conn = None
        cursor = None
        try:
            email = "test@example.com"
            conn = postgres_connection()
            cursor = conn.cursor()
            password_hash = encrypt_password(password).decode()
            cursor.execute("UPDATE Customer SET Password = %s WHERE Email = %s", (password_hash, email))
            conn.commit()
            flash('Your password has been reset successfully.', 'success')
            return redirect(url_for('login'))
        finally:
            if cursor: cursor.close()
            if conn: conn.close()

def generate_password_reset_token(email):
    return "MOCK_TOKEN_" + ''.join(random.choices(string.ascii_uppercase, k=10))

def verify_password_reset_token(token):
    return "test@example.com"

def send_password_reset_email(email, token):
    print(f"Password reset token for {email}: {token}")
    pass

# Product Creation Route
@app.route('/products/create', methods=['GET', 'POST'])
def create_product():
    if request.method == 'GET':
        return render_template('create_product.html')

    if request.method == 'POST':
        product_name = request.form['product_name']
        manufacturer = request.form['manufacturer']
        price = request.form['price']
        description = request.form['description']
        quantity = request.form['quantity']
        discount = request.form['discount']
        category = request.form['category']

        conn = None
        cursor = None
        try:
            conn = postgres_connection()
            cursor = conn.cursor(cursor_factory=RealDictCursor)

            cursor.execute("SELECT Category FROM Categories WHERE Category = %s", (category,))
            category_exists = cursor.fetchone()

            if not category_exists:
                cursor.execute("INSERT INTO Categories (Category) VALUES (%s)", (category,))
                conn.commit()

            query = "INSERT INTO Product (Manufacturer, Name, Price, Category, Description, Quantity, Discount) VALUES (%s, %s, %s, %s, %s, %s, %s)"
            values = (manufacturer, product_name, price, category, description, quantity, discount)
            cursor.execute(query, values)
            conn.commit()

            flash('Product added successfully!', 'success')
            return redirect(url_for('index'))
        finally:
            if cursor: cursor.close()
            if conn: conn.close()

# Product Detail Route
@app.route('/products/<product_id>')
def product_detail(product_id):
    conn = None
    cursor = None
    try:
        conn = postgres_connection()
        cursor = conn.cursor(cursor_factory=RealDictCursor)

        query_product = "SELECT * FROM Product WHERE Product_ID = %s"
        cursor.execute(query_product, (product_id,))
        raw_product = cursor.fetchone()

        if raw_product:
            # Map parameters precisely to fit the uppercase structure of the HTML
            product = {
                'Product_ID': raw_product['product_id'],
                'Manufacturer': raw_product['manufacturer'],
                'Name': raw_product['name'],
                'Price': float(raw_product['price']),
                'Category': raw_product['category'],
                'Description': raw_product['description'],
                'Quantity': raw_product['quantity'],
                'Discount': float(raw_product['discount']),
                'ImgURL': raw_product['imgurl']
            }

            query_warehouse = """
            SELECT SUM(Warehouse_Quantity) AS available_quantity
            FROM Warehouse
            WHERE Product_ID = %s AND Pincode = %s
            GROUP BY Product_ID
            """
            cursor.execute(query_warehouse, (product_id, session.get('nearest_warehouse_id')))
            warehouse_info = cursor.fetchone()

            available_quantity = warehouse_info['available_quantity'] if warehouse_info else 0

            if 'cart' in session and str(product_id) in session['cart']:
                session_product_quantity = session['cart'][str(product_id)]
                available_quantity -= session_product_quantity
                
            max_addable_quantity = max(0, min(10, available_quantity))
            return render_template('product_detail.html', product=product, max_addable_quantity=max_addable_quantity)
        else:
            flash('Product not found', 'error')
            return redirect(url_for('index'))
    finally:
        if cursor: cursor.close()
        if conn: conn.close()

def generate_cart_id(length=10):
    prefix = 'CART'
    digits = ''.join(random.choice(string.digits) for _ in range(length))
    return prefix + digits

@app.route('/cart/<cart_id>', methods=['GET', 'POST'])
def cart(cart_id):
    if 'customer_id' not in session:
        return redirect(url_for('login'))
    
    conn = None
    cursor = None
    if request.method == 'POST':
        action = request.form.get('action')

        try:
            conn = postgres_connection()
            cursor = conn.cursor(cursor_factory=RealDictCursor)
            
            if action == "remove":
                product_id = request.form['product_id']
                customer_id = session['customer_id']

                cursor.execute("""
                    SELECT Quantity FROM Cart 
                    WHERE Cart_ID = %s AND Product_ID = %s AND Customer_ID = %s
                """, (cart_id, int(product_id), customer_id))
                product = cursor.fetchone()
                
                if product:
                    remove_quantity = int(product['quantity'])
                    query = "DELETE FROM Cart WHERE Cart_ID = %s AND Customer_ID = %s AND Product_ID = %s"
                    cursor.execute(query, (cart_id, customer_id, int(product_id)))
                    conn.commit()

                    if 'cart' in session and str(product_id) in session['cart']:
                        del session['cart'][str(product_id)]
                        session['cart_count'] -= remove_quantity
                        session.modified = True
                    flash('Product removed from cart successfully!', 'success')
                else:
                    flash('Product not found in cart.', 'error')
                return redirect(url_for('cart', cart_id=cart_id))
            
            elif action == 'add':
                product_id = request.form['product_id']
                add_quantity = int(request.form['quantity'])
                customer_id = session['customer_id']

                cursor.execute("""
                    SELECT Quantity FROM Cart
                    WHERE Cart_ID = %s AND Customer_ID = %s AND Product_ID = %s
                """, (cart_id, customer_id, int(product_id)))
                existing_product = cursor.fetchone()

                cursor.execute("SELECT Price, Discount FROM Product WHERE Product_ID = %s", (int(product_id),))
                product_data = cursor.fetchone()

                if product_data:
                    price = float(product_data['price'])
                    discount = float(product_data['discount'])
                    offer = price * (1 - discount / 100)

                    if existing_product:
                        new_quantity = int(existing_product['quantity']) + add_quantity
                        cursor.execute("""
                            UPDATE Cart SET Quantity = %s
                            WHERE Cart_ID = %s AND Customer_ID = %s AND Product_ID = %s
                        """, (new_quantity, cart_id, customer_id, int(product_id)))
                    else:
                        cursor.execute("""
                            INSERT INTO Cart (Cart_ID, Customer_ID, Product_ID, Price, Offer, Quantity)
                            VALUES (%s, %s, %s, %s, %s, %s)
                        """, (cart_id, customer_id, int(product_id), price, offer, add_quantity))

                    conn.commit()

                    session['cart_count'] = session.get('cart_count', 0) + add_quantity
                    session_cart = session.get('cart', {})
                    session_cart[str(product_id)] = session_cart.get(str(product_id), 0) + add_quantity
                    session['cart'] = session_cart
                    session.modified = True
                    flash('Product added to cart successfully!', 'success')
                else:
                    flash('Product not found', 'error')
                return redirect(f'/cart/{cart_id}')
        finally:
            if cursor: cursor.close()
            if conn: conn.close()
    
    else:
        try:
            conn = postgres_connection()
            cursor = conn.cursor(cursor_factory=RealDictCursor)
            customer_id = session['customer_id']

            query = """
                SELECT p.Product_ID, p.Name, p.Description, c.Price, c.Offer, c.Quantity
                FROM Cart c
                JOIN Product p ON c.Product_ID = p.Product_ID
                WHERE c.Customer_ID = %s
            """
            cursor.execute(query, (customer_id,))
            cart_items = cursor.fetchall()
            return render_template('cart.html', cart_items=cart_items)
        finally:
            if cursor: cursor.close()
            if conn: conn.close()

# Category Route
@app.route('/category/<category_name>')
def category(category_name):
    if 'selected_address_id' not in session:
        flash('Please select an address to continue.', 'warning')
        return redirect(url_for('addresses'))

    customer_address_id = session['selected_address_id']
    nearest_warehouse_pin = find_nearest_warehouse(customer_address_id)

    if not nearest_warehouse_pin:
        flash('No nearest warehouse found.', 'error')
        return redirect(url_for('index'))

    conn = None
    cursor = None
    try:
        conn = postgres_connection()
        cursor = conn.cursor(cursor_factory=RealDictCursor)

        query = """
        SELECT p.Product_ID, p.Manufacturer, p.Name, p.Price, p.ImgURL, p.Description, p.Discount, w.Warehouse_Quantity
        FROM Product p
        JOIN Warehouse w ON p.Product_ID = w.Product_ID
        WHERE p.Category = %s AND w.Pincode = %s
        """
        cursor.execute(query, (category_name, nearest_warehouse_pin))
        products = cursor.fetchall()
        
        if 'cart' not in session:
            session['cart'] = {}
        
        for product in products:
            session_reserved = session['cart'].get(str(product['product_id']), 0)
            product['adjusted_quantity'] = max(product['warehouse_quantity'] - session_reserved, 0)
            
        return render_template('category.html', products=products, category_name=category_name)
    finally:
        if cursor: cursor.close()
        if conn: conn.close()

@app.route('/account', methods=['GET','POST'])
def account():
    if request.method == 'GET':
        return render_template('account.html')
    if request.method == 'POST':
        return "Account updated successfully!"
    
def generate_address_id(length=20):
    characters = string.ascii_letters + string.digits
    return ''.join(random.choice(characters) for i in range(length))

@app.route('/addresses', methods=['GET', 'POST'])
def addresses():
    if 'customer_id' not in session:
        return redirect(url_for('login'))
    
    customer_id = session['customer_id']
    conn = None
    cursor = None

    if request.method == 'POST':
        street_name = request.form['street_name']
        flat_no = request.form['flat_no']
        city = request.form['city']
        state = request.form['state']
        pincode = request.form['pincode']
        address_id = generate_address_id()

        try:
            conn = postgres_connection()
            cursor = conn.cursor()
            cursor.execute("""
                INSERT INTO Address (Address_ID, Customer_ID, Street_Name, Flat_No, City, State, Pincode) 
                VALUES (%s, %s, %s, %s, %s, %s, %s)
            """, (address_id, customer_id, street_name, flat_no, city, state, pincode))
            conn.commit()
            flash('Address added successfully!', 'success')
            return redirect(url_for('addresses'))
        finally:
            if cursor: cursor.close()
            if conn: conn.close()

    try:
        conn = postgres_connection()
        cursor = conn.cursor(cursor_factory=RealDictCursor)
        cursor.execute("SELECT * FROM Address WHERE Customer_ID = %s", (customer_id,))
        addresses = cursor.fetchall()
        return render_template('addresses.html', addresses=addresses)
    finally:
        if cursor: cursor.close()
        if conn: conn.close()

@app.route('/select_address', methods=['POST'])
def select_address():
    if 'customer_id' not in session:
        return redirect(url_for('login'))
    
    selected_address_id = request.form['selected_address']
    customer_id = session['customer_id']

    conn = None
    cursor = None
    try:
        conn = postgres_connection()
        cursor = conn.cursor()
        cursor.execute("""
            UPDATE Customer SET Current_Address_ID = %s WHERE Customer_ID = %s
        """, (selected_address_id, customer_id))
        conn.commit()

        session['selected_address_id'] = selected_address_id
        nearest_warehouse_id = find_nearest_warehouse(session['selected_address_id'])
        session['nearest_warehouse_id'] = nearest_warehouse_id

        flash('Address selected successfully!', 'success')
        return redirect(url_for('index'))
    finally:
        if cursor: cursor.close()
        if conn: conn.close()

@app.route('/order_history')
def order_history():
    if 'customer_id' not in session:
        flash("Please log in to view your order history", "info")
        return redirect(url_for('login'))

    customer_id = session['customer_id']
    conn = None
    cursor = None

    try:
        conn = postgres_connection()
        cursor = conn.cursor(cursor_factory=RealDictCursor)
        cursor.execute("""
            SELECT 
                o.Order_ID, o.Customer_ID, o.Payment_ID, prod.Product_ID,
                prod.Name AS Product_Name, o.Quantity, prod.Price,
                (o.Quantity * prod.Price) AS Total_Price, pay.Status AS Payment_Status, o.Order_Placed_At
            FROM Orders o
            JOIN Product prod ON o.Product_ID = prod.Product_ID
            JOIN Payment pay ON o.Payment_ID = pay.Payment_ID
            WHERE o.Customer_ID = %s
            ORDER BY o.Order_Placed_At DESC
        """, (customer_id,))
        orders = cursor.fetchall()
        
        grouped_orders = {}
        for order in orders:
            order_id = order['order_id']
            if order_id not in grouped_orders:
                # Compile dictionary matching your precise uppercase template hooks
                grouped_orders[order_id] = {
                    'Order_ID': order_id,
                    'Customer_ID': order['customer_id'],
                    'Payment_ID': order['payment_id'],
                    'Payment_Status': order['payment_status'],
                    'Order_Placed_At': order['order_placed_at'],
                    'Products': [],
                    'Total_Price': 0.0
                }
            grouped_orders[order_id]['Products'].append({
                'Product_ID': order['product_id'],
                'Product_Name': order['product_name'],
                'Quantity': order['quantity'],
                'Price': float(order['price']),
                'Total_Price': float(order['total_price'])
            })
            grouped_orders[order_id]['Total_Price'] += float(order['total_price'])
            
        return render_template('order_history.html', orders=list(grouped_orders.values()))
    finally:
        if cursor: cursor.close()
        if conn: conn.close()

@app.route('/checkout', methods=['GET', 'POST'])
def checkout():
    conn = None
    cursor = None
    if request.method == 'GET':
        if 'customer_id' not in session:
            return redirect(url_for('login'))

        customer_id = session['customer_id']
        try:
            conn = postgres_connection()
            cursor = conn.cursor(cursor_factory=RealDictCursor)
            cursor.execute("""
                SELECT p.Name, c.Price, c.Quantity
                FROM Cart c
                JOIN Product p ON c.Product_ID = p.Product_ID
                WHERE c.Customer_ID = %s
            """, (customer_id,))
            cart_items = cursor.fetchall()
            total = sum(float(item['price']) * int(item['quantity']) for item in cart_items)
            return render_template('checkout.html', cart_items=cart_items, total=total)
        finally:
            if cursor: cursor.close()
            if conn: conn.close()

    elif request.method == 'POST':
        if 'customer_id' not in session or 'cart_id' not in session:
            flash('Session expired or invalid. Please login again.', 'error')
            return redirect(url_for('login'))

        customer_id = session['customer_id']
        cart_id = session['cart_id']

        try:
            conn = postgres_connection()
            cursor = conn.cursor(cursor_factory=RealDictCursor)

            cursor.execute("LOCK TABLE Cart IN EXCLUSIVE MODE;")
            cursor.execute("LOCK TABLE Product IN EXCLUSIVE MODE;")
            cursor.execute("LOCK TABLE Warehouse IN EXCLUSIVE MODE;")
            cursor.execute("LOCK TABLE Payment IN EXCLUSIVE MODE;")
            cursor.execute("LOCK TABLE Orders IN EXCLUSIVE MODE;")

            cursor.execute("""
                SELECT p.Product_ID, p.Name, c.Price, c.Quantity
                FROM Cart c
                JOIN Product p ON c.Product_ID = p.Product_ID
                WHERE c.Customer_ID = %s
            """, (customer_id,))
            cart_items = cursor.fetchall()
            
            cursor.execute("SELECT Payment_ID FROM Payment WHERE Cart_ID=%s AND Customer_ID=%s;", (cart_id, customer_id))  
            payment_row = cursor.fetchone()
            payment_id = payment_row['payment_id'] if payment_row else 'PAY_ERR'
            
            cursor.execute("UPDATE Payment SET Status = 'Completed' WHERE Cart_ID = %s AND Customer_ID = %s", (cart_id, customer_id))
            
            order_id = f"ORD{payment_id}"
            for item in cart_items:
                if item['quantity'] > 0:
                    cursor.execute("""
                        INSERT INTO Orders (Order_ID, Customer_ID, Payment_ID, Product_ID, Quantity)
                        VALUES (%s, %s, %s, %s, %s)
                    """, (order_id, customer_id, payment_id, item['product_id'], item['quantity']))
                    
                    cursor.execute("""
                        UPDATE Warehouse SET Warehouse_Quantity = Warehouse_Quantity - %s
                        WHERE Product_ID = %s AND Pincode = %s
                    """, (item['quantity'], item['product_id'], session.get('nearest_warehouse_id')))

            cursor.execute("DELETE FROM Cart WHERE Customer_ID = %s", (customer_id,))
            conn.commit()
            
            session['cart'] = {}
            session['cart_count'] = 0
            
            new_cart_id = generate_cart_id()
            cursor_write = conn.cursor()
            insert_new_cart_and_payment(cursor_write, new_cart_id, customer_id)
            conn.commit()
            cursor_write.close()
            
            session['cart_id'] = new_cart_id
            flash('Order placed successfully!', 'success')
            return redirect(url_for('order_history'))
            
        except PostgreSQLError as e:
            print("PostgreSQL Error during checkout:", e)
            if conn: conn.rollback()
            flash('Checkout failed. Stock limits exceeded.', 'error')
            return redirect(url_for('checkout'))
        finally:
            if cursor: cursor.close()
            if conn: conn.close()

# Main Store Homepage Route - Dynamic Catalog Loop Array Mapping
@app.route('/')
def index():
    conn = None
    cursor = None
    try:
        conn = postgres_connection()
        cursor = conn.cursor(cursor_factory=RealDictCursor)
        
        # Pull products along with their calculated cross-warehouse tracking stock sums
        query_all_products = """
            SELECT 
                p.product_id AS "Product_ID",
                p.name AS "Name",
                p.manufacturer AS "Manufacturer",
                p.price AS "Price",
                p.category AS "Category",
                p.imgurl AS "ImgURL",
                p.description AS "Description",
                p.discount AS "Discount",
                COALESCE(SUM(w.warehouse_quantity), 0) AS "Quantity"
            FROM Product p
            LEFT JOIN Warehouse w ON p.product_id = w.product_id
            GROUP BY p.product_id, p.name, p.manufacturer, p.price, p.category, p.imgurl, p.description, p.discount
            ORDER BY p.product_id ASC;
        """
        cursor.execute(query_all_products)
        products_raw = cursor.fetchall()
        
        # Cleanly convert decimal parameters to standard float numbers for frontend mapping blocks
        products = []
        for item in products_raw:
            products.append({
                'Product_ID': item['Product_ID'],
                'Name': item['Name'],
                'Manufacturer': item['Manufacturer'],
                'Price': float(item['Price']),
                'Category': item['Category'],
                'ImgURL': item['ImgURL'],
                'Description': item['Description'],
                'Discount': float(item['Discount']),
                'Quantity': int(item['Quantity'])
            })
            
        # Send the variables to home.html matching the template's expected hooks
        return render_template('home.html', products=products)
        
    except Exception as e:
        print("Error displaying homepage items:", e)
        # Fallback safe declaration if something breaks within underlying tables
        return render_template('home.html', products=[])
    finally:
        if cursor: cursor.close()
        if conn: conn.close()

if __name__ == '__main__':
    app.run(debug=True)