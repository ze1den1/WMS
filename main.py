import random

from flask import Flask, render_template, request, redirect, url_for, flash, jsonify
from flask_sqlalchemy import SQLAlchemy
from flask_login import LoginManager, UserMixin, login_user, login_required, logout_user, current_user
from werkzeug.security import generate_password_hash, check_password_hash
from datetime import datetime, timedelta

app = Flask(__name__)
app.config.from_object('config.Config')

login_manager = LoginManager()
login_manager.init_app(app)
login_manager.login_view = 'login'

db = SQLAlchemy(app)


class User(UserMixin, db.Model):
    __tablename__ = 'users'
    id = db.Column(db.Integer, primary_key=True)
    fullname = db.Column(db.String(100), nullable=False)
    username = db.Column(db.String(50), unique=True, nullable=False)
    password_hash = db.Column(db.String(200), nullable=False)
    role = db.Column(db.String(20), default='worker')  # 'admin' or 'worker'
    created_at = db.Column(db.DateTime, default=datetime.now)

    def set_password(self, password):
        self.password_hash = generate_password_hash(password)

    def check_password(self, password):
        return check_password_hash(self.password_hash, password)


class Warehouse(db.Model):
    __tablename__ = 'warehouses'
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(100), nullable=False)
    address = db.Column(db.String(200))
    lines = db.relationship('Line', backref='warehouse', lazy=True)


class Line(db.Model):
    __tablename__ = 'lines'
    id = db.Column(db.Integer, primary_key=True)
    number = db.Column(db.Integer, nullable=False)
    warehouse_id = db.Column(db.Integer, db.ForeignKey('warehouses.id'), nullable=False)
    width = db.Column(db.Integer)
    shelves = db.relationship('Shelf', backref='line', lazy=True)


class Shelf(db.Model):
    __tablename__ = 'shelves'
    id = db.Column(db.Integer, primary_key=True)
    number = db.Column(db.Integer, nullable=False)
    line_id = db.Column(db.Integer, db.ForeignKey('lines.id'), nullable=False)
    width = db.Column(db.Integer)
    cells = db.relationship('Cell', backref='shelf', lazy=True)


class Cell(db.Model):
    __tablename__ = 'cells'
    id = db.Column(db.Integer, primary_key=True)
    number = db.Column(db.Integer, nullable=False)
    shelf_id = db.Column(db.Integer, db.ForeignKey('shelves.id'), nullable=False)
    capacity = db.Column(db.Integer, default=100)
    current_load = db.Column(db.Integer, default=0)
    placements = db.relationship('Placement', backref='cell', lazy=True)


class ProductGroup(db.Model):
    __tablename__ = 'product_groups'
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(100), nullable=False)
    description = db.Column(db.Text)
    products = db.relationship('Product', backref='group', lazy=True)


class Measure(db.Model):
    __tablename__ = 'measures'
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(50), nullable=False)
    short_name = db.Column(db.String(10), nullable=False)
    products = db.relationship('Product', backref='measure', lazy=True)


class Product(db.Model):
    __tablename__ = 'products'
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(200), nullable=False)
    group_id = db.Column(db.Integer, db.ForeignKey('product_groups.id'), nullable=False)
    measure_id = db.Column(db.Integer, db.ForeignKey('measures.id'), nullable=False)
    article = db.Column(db.String(50), unique=True, nullable=False)
    description = db.Column(db.Text)
    min_quantity = db.Column(db.Integer, default=0)
    max_quantity = db.Column(db.Integer, default=1000)
    current_quantity = db.Column(db.Integer, default=0)
    barcode = db.Column(db.String(50), unique=True)
    price = db.Column(db.Float, default=0.0)
    placements = db.relationship('Placement', backref='product', lazy=True)
    operations = db.relationship('Operation', backref='product', lazy=True)

    def update_total_quantity(self):
        """Обновляет общее количество товара на складе"""
        total = sum(placement.quantity for placement in self.placements)
        self.current_quantity = total
        return total


class Placement(db.Model):
    __tablename__ = 'placements'
    id = db.Column(db.Integer, primary_key=True)
    product_id = db.Column(db.Integer, db.ForeignKey('products.id'), nullable=False)
    cell_id = db.Column(db.Integer, db.ForeignKey('cells.id'), nullable=False)
    quantity = db.Column(db.Integer, nullable=False, default=0)
    last_updated = db.Column(db.DateTime, default=datetime.now, onupdate=datetime.now)


class Operation(db.Model):
    __tablename__ = 'operations'
    id = db.Column(db.Integer, primary_key=True)
    operation_type = db.Column(db.String(20), nullable=False)  # 'incoming', 'outgoing', 'move', 'adjustment'
    product_id = db.Column(db.Integer, db.ForeignKey('products.id'), nullable=False)
    from_cell_id = db.Column(db.Integer, db.ForeignKey('cells.id'))
    to_cell_id = db.Column(db.Integer, db.ForeignKey('cells.id'))
    quantity = db.Column(db.Integer, nullable=False)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False)
    operation_date = db.Column(db.DateTime, default=datetime.now)
    notes = db.Column(db.Text)  # Примечания к операции
    user = db.relationship('User', backref='operations')

    def __repr__(self):
        return f'<Operation {self.id}: {self.operation_type} {self.quantity} of product {self.product_id}>'


def validate_operation_data(data):
    """Валидация данных операции"""
    errors = []

    valid_types = ['incoming', 'outgoing', 'move', 'adjustment']
    if data.get('operation_type') not in valid_types:
        errors.append('Неверный тип операции')

    try:
        quantity = int(data.get('quantity', 0))
        if quantity <= 0:
            errors.append('Количество должно быть положительным числом')
    except ValueError:
        errors.append('Некорректное количество')

    product = Product.query.get(data.get('product_id'))
    if not product:
        errors.append('Товар не найден')

    return errors, quantity, product


def process_operation(operation):
    """
    Обрабатывает операцию и обновляет размещения товаров
    Возвращает (success, message)
    """
    try:
        if operation.operation_type == 'incoming':
            if not operation.to_cell_id:
                return False, "Укажите ячейку для размещения"

            placement = Placement.query.filter_by(
                product_id=operation.product_id,
                cell_id=operation.to_cell_id
            ).first()

            if placement:
                placement.quantity += operation.quantity
                placement.last_updated = datetime.now()
            else:
                placement = Placement(
                    product_id=operation.product_id,
                    cell_id=operation.to_cell_id,
                    quantity=operation.quantity
                )
                db.session.add(placement)

            cell = Cell.query.get(operation.to_cell_id)
            if cell:
                load_increase = min(operation.quantity, 100)
                cell.current_load = min(100, (cell.current_load or 0) + load_increase)

            return True, f"Добавлено {operation.quantity} единиц товара"

        elif operation.operation_type == 'outgoing':
            if not operation.from_cell_id:
                placements = Placement.query.filter_by(
                    product_id=operation.product_id
                ).order_by(Placement.quantity.desc()).all()

                if not placements:
                    return False, "Товар не найден на складе"

                remaining = operation.quantity
                for placement in placements:
                    if remaining <= 0:
                        break

                    to_take = min(remaining, placement.quantity)
                    placement.quantity -= to_take
                    remaining -= to_take

                    cell = Cell.query.get(placement.cell_id)
                    if cell:
                        load_decrease = min(to_take, 100)
                        cell.current_load = max(0, (cell.current_load or 0) - load_decrease)

                    placement.last_updated = datetime.now()

                if remaining > 0:
                    return False, f"Недостаточно товара на складе. Не хватает {remaining} единиц"

            else:
                placement = Placement.query.filter_by(
                    product_id=operation.product_id,
                    cell_id=operation.from_cell_id
                ).first()

                if not placement:
                    return False, "Товар не найден в указанной ячейке"

                if placement.quantity < operation.quantity:
                    return False, f"Недостаточно товара в ячейке. Доступно: {placement.quantity}"

                placement.quantity -= operation.quantity
                placement.last_updated = datetime.now()

                cell = Cell.query.get(operation.from_cell_id)
                if cell:
                    load_decrease = min(operation.quantity, 100)
                    cell.current_load = max(0, (cell.current_load or 0) - load_decrease)

            return True, f"Списано {operation.quantity} единиц товара"

        elif operation.operation_type == 'move':
            if not operation.from_cell_id or not operation.to_cell_id:
                return False, "Укажите исходную и целевую ячейки"

            if operation.from_cell_id == operation.to_cell_id:
                return False, "Исходная и целевая ячейки должны быть разными"

            from_placement = Placement.query.filter_by(
                product_id=operation.product_id,
                cell_id=operation.from_cell_id
            ).first()

            if not from_placement:
                return False, "Товар не найден в исходной ячейке"

            if from_placement.quantity < operation.quantity:
                return False, f"Недостаточно товара для перемещения. Доступно: {from_placement.quantity}"

            from_placement.quantity -= operation.quantity
            from_placement.last_updated = datetime.now()

            from_cell = Cell.query.get(operation.from_cell_id)
            if from_cell:
                load_decrease = min(operation.quantity, 100)
                from_cell.current_load = max(0, (from_cell.current_load or 0) - load_decrease)

            to_placement = Placement.query.filter_by(
                product_id=operation.product_id,
                cell_id=operation.to_cell_id
            ).first()

            if to_placement:
                to_placement.quantity += operation.quantity
                to_placement.last_updated = datetime.now()
            else:
                to_placement = Placement(
                    product_id=operation.product_id,
                    cell_id=operation.to_cell_id,
                    quantity=operation.quantity
                )
                db.session.add(to_placement)

            to_cell = Cell.query.get(operation.to_cell_id)
            if to_cell:
                load_increase = min(operation.quantity, 100)
                to_cell.current_load = min(100, (to_cell.current_load or 0) + load_increase)

            return True, f"Перемещено {operation.quantity} единиц товара"

        elif operation.operation_type == 'adjustment':
            if not operation.to_cell_id:
                return False, "Укажите ячейку для корректировки"

            placement = Placement.query.filter_by(
                product_id=operation.product_id,
                cell_id=operation.to_cell_id
            ).first()

            if not placement:
                return False, "Товар не найден в указанной ячейке"

            placement.quantity = operation.quantity
            placement.last_updated = datetime.now()

            cell = Cell.query.get(operation.to_cell_id)
            if cell:
                cell.current_load = min(100, operation.quantity)

            return True, f"Количество товара скорректировано до {operation.quantity} единиц"

        else:
            return False, "Неизвестный тип операции"

    except Exception as e:
        return False, str(e)


@app.context_processor
def inject_stats():
    def get_user_count():
        return User.query.count()
    return dict(total_users=get_user_count())


@login_manager.user_loader
def load_user(user_id):
    return User.query.get(int(user_id))


@app.route('/api/operation_stats')
@login_required
def get_operation_stats():
    """API для получения статистики по операциям"""
    today = datetime.now().date()

    today_operations = Operation.query.filter(
        db.func.date(Operation.operation_date) == today
    ).all()

    type_stats = {}
    for op_type in ['incoming', 'outgoing', 'move', 'adjustment']:
        count = Operation.query.filter(
            Operation.operation_type == op_type,
            db.func.date(Operation.operation_date) == today
        ).count()
        type_stats[op_type] = count

    from sqlalchemy import func
    popular_products = db.session.query(
        Product.name,
        func.sum(Operation.quantity).label('total_quantity')
    ).join(Operation, Product.id == Operation.product_id
           ).filter(db.func.date(Operation.operation_date) == today
                    ).group_by(Product.id
                               ).order_by(func.sum(Operation.quantity).desc()
                                          ).limit(5).all()

    return jsonify({
        'today_total': len(today_operations),
        'type_stats': type_stats,
        'popular_products': [
            {'name': name, 'quantity': int(qty)}
            for name, qty in popular_products
        ]
    })


@app.route('/')
def index():
    return render_template('index.html')


@app.route('/login', methods=['GET', 'POST'])
def login():
    if current_user.is_authenticated:
        return redirect(url_for('dashboard'))

    if request.method == 'POST':
        username = request.form.get('username')
        password = request.form.get('password')
        user = User.query.filter_by(username=username).first()

        if user and user.check_password(password):
            login_user(user)
            next_page = request.args.get('next')
            return redirect(next_page or url_for('dashboard'))
        else:
            flash('Неверное имя пользователя или пароль', 'danger')

    return render_template('login.html')


@app.route('/logout')
@login_required
def logout():
    logout_user()
    return redirect(url_for('index'))


@app.route('/dashboard')
@login_required
def dashboard():
    total_products = Product.query.count()
    total_operations_today = Operation.query.filter(
        db.func.date(Operation.operation_date) == datetime.today().date()
    ).count()

    cells = Cell.query.all()
    load_distribution = {
        'high': len([c for c in cells if c.current_load > 80]),
        'medium': len([c for c in cells if 50 <= c.current_load <= 80]),
        'low': len([c for c in cells if c.current_load < 50])
    }
    recent_operations = Operation.query.all()

    return render_template('dashboard.html',
                           total_products=total_products,
                           total_operations_today=total_operations_today,
                           load_distribution=load_distribution,
                           recent_operations=recent_operations)


@app.route('/profile', methods=['GET', 'POST'])
@login_required
def profile():
    if request.method == 'POST':
        if 'change_password' in request.form:
            current_password = request.form.get('current_password')
            new_password = request.form.get('new_password')
            confirm_password = request.form.get('confirm_password')

            if not current_user.check_password(current_password):
                flash('Текущий пароль неверен', 'danger')
            elif new_password != confirm_password:
                flash('Новые пароли не совпадают', 'danger')
            elif len(new_password) < 6:
                flash('Пароль должен содержать минимум 6 символов', 'danger')
            else:
                current_user.set_password(new_password)
                db.session.commit()
                flash('Пароль успешно изменен', 'success')

        elif 'update_profile' in request.form:
            fullname = request.form.get('fullname')
            if fullname:
                current_user.fullname = fullname
                db.session.commit()
                flash('Профиль обновлен', 'success')

    return render_template('profile.html')


@app.route('/admin/users')
@login_required
def admin_users():
    if current_user.role != 'admin':
        flash('Доступ запрещен', 'danger')
        return redirect(url_for('dashboard'))

    users = User.query.order_by(User.created_at.desc()).all()
    return render_template('admin_users.html', users=users)


@app.route('/admin/add-user', methods=['GET', 'POST'])
@login_required
def admin_add_user():
    if current_user.role != 'admin':
        flash('Доступ запрещен', 'danger')
        return redirect(url_for('dashboard'))

    if request.method == 'POST':
        fullname = request.form.get('fullname')
        username = request.form.get('username')
        password = request.form.get('password')
        role = request.form.get('role', 'worker')

        if User.query.filter_by(username=username).first():
            flash('Пользователь с таким логином уже существует', 'danger')
        else:
            user = User(
                fullname=fullname,
                username=username,
                role=role
            )
            user.set_password(password)
            db.session.add(user)
            db.session.commit()
            flash('Пользователь успешно добавлен', 'success')
            return redirect(url_for('admin_users'))

    return render_template('admin_add_user.html')


@app.route('/admin/edit-user/<int:user_id>', methods=['GET', 'POST'])
@login_required
def admin_edit_user(user_id):
    if current_user.role != 'admin':
        flash('Доступ запрещен', 'danger')
        return redirect(url_for('dashboard'))

    user = User.query.get_or_404(user_id)

    if request.method == 'POST':
        if 'update_user' in request.form:
            user.fullname = request.form.get('fullname')
            user.username = request.form.get('username')
            user.role = request.form.get('role', 'worker')

            new_password = request.form.get('new_password')
            if new_password:
                if len(new_password) >= 6:
                    user.set_password(new_password)
                else:
                    flash('Пароль должен содержать минимум 6 символов', 'danger')
                    return redirect(url_for('admin_edit_user', user_id=user_id))

            db.session.commit()
            flash('Данные пользователя обновлены', 'success')
            return redirect(url_for('admin_users'))

        elif 'delete_user' in request.form:
            if user.id == current_user.id:
                flash('Нельзя удалить собственный аккаунт', 'danger')
            else:
                db.session.delete(user)
                db.session.commit()
                flash('Пользователь удален', 'success')
                return redirect(url_for('admin_users'))

    return render_template('admin_edit_user.html', user=user)


@app.route('/products')
@login_required
def products():
    category = request.args.get('category', '')
    name = request.args.get('name', '')
    location = request.args.get('location', '')

    query = Product.query

    if category:
        query = query.filter(Product.group_id == category)
    if name:
        query = query.filter(Product.name.ilike(f'%{name}%'))

    products = query.order_by(Product.name).all()

    categories = ProductGroup.query.all()

    return render_template('products.html',
                           products=products,
                           categories=categories,
                           filters={'category': category, 'name': name, 'location': location})


@app.route('/product/<int:product_id>')
@login_required
def product_detail(product_id):
    product = Product.query.get_or_404(product_id)

    operations = Operation.query.filter_by(product_id=product_id) \
        .order_by(Operation.operation_date.desc()).all()

    placements = Placement.query.filter_by(product_id=product_id).all()

    return render_template('product_detail.html',
                           product=product,
                           operations=operations,
                           placements=placements)


@app.route('/statistics')
@login_required
def statistics():
    period = request.args.get('period', 'week')

    end_date = datetime.now()
    if period == 'day':
        start_date = end_date.replace(hour=0, minute=0, second=0, microsecond=0)
    elif period == 'week':
        start_date = end_date - timedelta(days=7)
    elif period == 'month':
        start_date = end_date - timedelta(days=30)
    else:
        start_date = end_date - timedelta(days=7)

    incoming_ops = Operation.query.filter(
        Operation.operation_type == 'incoming',
        Operation.operation_date >= start_date,
        Operation.operation_date <= end_date
    ).all()

    outgoing_ops = Operation.query.filter(
        Operation.operation_type == 'outgoing',
        Operation.operation_date >= start_date,
        Operation.operation_date <= end_date
    ).all()

    incoming_total = sum(op.quantity for op in incoming_ops)
    outgoing_total = sum(op.quantity for op in outgoing_ops)
    difference = incoming_total - outgoing_total

    category_stats = []
    groups = ProductGroup.query.all()
    for group in groups:
        group_products = Product.query.filter_by(group_id=group.id).all()
        product_ids = [p.id for p in group_products]

        group_incoming = sum(op.quantity for op in incoming_ops if op.product_id in product_ids)
        group_outgoing = sum(op.quantity for op in outgoing_ops if op.product_id in product_ids)

        summ = 0
        for p in group_products:
            for q in p.placements:
                summ += q.quantity

        category_stats.append({
            'name': group.name,
            'incoming': group_incoming,
            'outgoing': group_outgoing,
            'current': summ
        })

    cells = Cell.query.all()
    load_stats = {
        'high': len([c for c in cells if c.current_load > 80]),
        'medium': len([c for c in cells if 50 <= c.current_load <= 80]),
        'low': len([c for c in cells if c.current_load < 50])
    }

    return render_template('statistics.html',
                           period=period,
                           incoming_total=incoming_total,
                           outgoing_total=outgoing_total,
                           difference=difference,
                           category_stats=category_stats,
                           load_stats=load_stats,
                           start_date=start_date,
                           end_date=end_date)


# @app.route('/api/add_operation', methods=['POST'])
# @login_required
# def add_operation():
#     if current_user.role != 'admin':
#         return jsonify({'error': 'Доступ запрещен'}), 403
#
#     data = request.json
#     operation_type = data.get('type')
#     product_id = data.get('product_id')
#     quantity = data.get('quantity')
#     cell_id = data.get('cell_id')
#
#     if not all([operation_type, product_id, quantity]):
#         return jsonify({'error': 'Не все поля заполнены'}), 400
#
#     operation = Operation(
#         operation_type=operation_type,
#         product_id=product_id,
#         cell_id=cell_id,
#         quantity=quantity,
#         user_id=current_user.id
#     )
#
#     if cell_id:
#         placement = Placement.query.filter_by(
#             product_id=product_id,
#             cell_id=cell_id
#         ).first()
#
#         if placement:
#             if operation_type == 'incoming':
#                 placement.quantity += quantity
#             elif operation_type == 'outgoing':
#                 placement.quantity -= quantity
#                 if placement.quantity < 0:
#                     placement.quantity = 0
#         else:
#             placement = Placement(
#                 product_id=product_id,
#                 cell_id=cell_id,
#                 quantity=quantity if operation_type == 'incoming' else -quantity
#             )
#             db.session.add(placement)
#
#     db.session.add(operation)
#     db.session.commit()
#
#     return jsonify({'success': True, 'operation_id': operation.id})


@app.route('/api/cell_load')
@login_required
def get_cell_load():
    cells = Cell.query.all()
    load_data = []
    for cell in cells:
        load_data.append({
            'id': cell.id,
            'number': cell.number,
            'load': cell.current_load,
            'shelf': cell.shelf.number if cell.shelf else 0,
            'line': cell.shelf.line.number if cell.shelf and cell.shelf.line else 0,
            'warehouse': cell.shelf.line.warehouse.name if cell.shelf and cell.shelf.line and cell.shelf.line.warehouse else ''
        })

    return jsonify(load_data)


def init_test_data():
    """Создание тестовых данных для демонстрации"""
    with app.app_context():
        groups = [
            ProductGroup(name='Электроника', description='Техника и гаджеты'),
            ProductGroup(name='Одежда', description='Одежда и аксессуары'),
            ProductGroup(name='Книги', description='Книжная продукция'),
            ProductGroup(name='Продукты', description='Продукты питания'),
            ProductGroup(name='Мебель', description='Мебель и интерьер')
        ]

        for group in groups:
            if not ProductGroup.query.filter_by(name=group.name).first():
                db.session.add(group)

        measures = [
            Measure(name='штука', short_name='шт'),
            Measure(name='килограмм', short_name='кг'),
            Measure(name='литр', short_name='л'),
            Measure(name='метр', short_name='м'),
            Measure(name='упаковка', short_name='уп')
        ]

        for measure in measures:
            if not Measure.query.filter_by(name=measure.name).first():
                db.session.add(measure)

        warehouse = Warehouse(name='Основной склад', address='ул. Складская, 1')
        if not Warehouse.query.filter_by(name=warehouse.name).first():
            db.session.add(warehouse)
            db.session.flush()

            for line_num in range(1, 4):
                line = Line(number=line_num, warehouse_id=warehouse.id, width=100)
                db.session.add(line)
                db.session.flush()

                for shelf_num in range(1, 6):
                    shelf = Shelf(number=shelf_num, line_id=line.id, width=80)
                    db.session.add(shelf)
                    db.session.flush()

                    for cell_num in range(1, 11):
                        cell = Cell(
                            number=cell_num,
                            shelf_id=shelf.id,
                            capacity=100,
                            current_load=random.randint(0, 100)
                        )
                        db.session.add(cell)

        products_data = [
            {'name': 'Смартфон Samsung', 'group': 'Электроника', 'measure': 'штука', 'article': 'SM001'},
            {'name': 'Ноутбук HP', 'group': 'Электроника', 'measure': 'штука', 'article': 'NT002'},
            {'name': 'Футболка мужская', 'group': 'Одежда', 'measure': 'штука', 'article': 'FT003'},
            {'name': 'Джинсы', 'group': 'Одежда', 'measure': 'штука', 'article': 'JN004'},
            {'name': 'Роман "Война и мир"', 'group': 'Книги', 'measure': 'штука', 'article': 'BK005'},
            {'name': 'Сахар', 'group': 'Продукты', 'measure': 'килограмм', 'article': 'PR006'},
            {'name': 'Стул офисный', 'group': 'Мебель', 'measure': 'штука', 'article': 'ST007'},
            {'name': 'Наушники беспроводные', 'group': 'Электроника', 'measure': 'штука', 'article': 'HP008'},
            {'name': 'Кофе в зернах', 'group': 'Продукты', 'measure': 'килограмм', 'article': 'CF009'},
            {'name': 'Книга по Python', 'group': 'Книги', 'measure': 'штука', 'article': 'PY010'},
        ]

        for prod_data in products_data:
            if not Product.query.filter_by(article=prod_data['article']).first():
                group = ProductGroup.query.filter_by(name=prod_data['group']).first()
                measure = Measure.query.filter_by(name=prod_data['measure']).first()

                if group and measure:
                    product = Product(
                        name=prod_data['name'],
                        group_id=group.id,
                        measure_id=measure.id,
                        article=prod_data['article'],
                        description=f'Тестовый товар: {prod_data["name"]}',
                        min_quantity=10,
                        max_quantity=1000
                    )
                    db.session.add(product)

        db.session.commit()
        print("Тестовые данные успешно созданы!")


@app.route('/api/warehouse_load')
@login_required
def warehouse_load():
    cells = Cell.query.all()
    load_data = []
    for cell in cells:
        cell_info = {
            'id': cell.id,
            'load': cell.current_load,
            'status': 'high' if cell.current_load > 80 else 'medium' if cell.current_load > 50 else 'low',
            'location': f"Л{cell.shelf.line.number if cell.shelf else 0}-С{cell.shelf.number if cell.shelf else 0}-Я{cell.number}"
        }
        load_data.append(cell_info)
    return jsonify(load_data)


@app.route('/operations')
@login_required
def operations():
    """Страница управления операциями"""
    recent_operations = Operation.query.order_by(
        Operation.operation_date.desc()
    ).limit(50).all()

    return render_template('operations.html',
                           operations=recent_operations)


@app.route('/operations/add', methods=['GET', 'POST'])
@login_required
def add_operation():
    """Страница добавления новой операции"""
    if request.method == 'POST':
        operation_type = request.form.get('operation_type')
        product_id = request.form.get('product_id')
        quantity = request.form.get('quantity')
        cell_id = request.form.get('cell_id')
        from_cell_id = request.form.get('from_cell_id')
        notes = request.form.get('notes')

        if not all([operation_type, product_id, quantity]):
            flash('Заполните обязательные поля', 'danger')
            return redirect(url_for('add_operation'))

        try:
            quantity = int(quantity)
            product_id = int(product_id)
            cell_id = int(cell_id) if cell_id else None
            from_cell_id = int(from_cell_id) if from_cell_id else None

            product = Product.query.get_or_404(product_id)

            if cell_id:
                cell = Cell.query.get(cell_id)
                if not cell:
                    flash('Указанная ячейка не найдена', 'danger')
                    return redirect(url_for('add_operation'))

            if from_cell_id:
                from_cell = Cell.query.get(from_cell_id)
                if not from_cell:
                    flash('Указанная исходная ячейка не найдена', 'danger')
                    return redirect(url_for('add_operation'))

            operation = Operation(
                operation_type=operation_type,
                product_id=product_id,
                to_cell_id=cell_id,
                from_cell_id=from_cell_id,
                quantity=quantity,
                user_id=current_user.id,
                notes=notes
            )

            success, message = process_operation(operation)

            if success:
                db.session.add(operation)

                product.update_total_quantity()

                db.session.commit()
                flash(f'Операция успешно добавлена. {message}', 'success')
                return redirect(url_for('operations'))
            else:
                flash(f'Ошибка: {message}', 'danger')
                return redirect(url_for('add_operation'))

        except ValueError:
            flash('Некорректные данные', 'danger')
            return redirect(url_for('add_operation'))
        except Exception as e:
            db.session.rollback()
            flash(f'Ошибка при добавлении операции: {str(e)}', 'danger')
            return redirect(url_for('add_operation'))

    products = Product.query.order_by(Product.name).all()
    cells = Cell.query.all()

    cell_groups = {}
    for cell in cells:
        shelf = cell.shelf
        line = shelf.line if shelf else None
        warehouse = line.warehouse if line else None

        if warehouse and line and shelf:
            key = f"{warehouse.name} - Линия {line.number}"
            if key not in cell_groups:
                cell_groups[key] = []

            cell_groups[key].append({
                'id': cell.id,
                'name': f"Стеллаж {shelf.number}, Ячейка {cell.number}",
                'load': cell.current_load,
                'capacity': cell.capacity
            })

    return render_template('add_operation.html',
                           products=products,
                           cell_groups=cell_groups)


@app.route('/api/products/search')
@login_required
def search_products():
    """API для поиска товаров"""
    query = request.args.get('q', '')

    if not query:
        return jsonify([])

    products = Product.query.filter(
        (Product.name.ilike(f'%{query}%')) |
        (Product.article.ilike(f'%{query}%'))
    ).limit(10).all()

    result = []
    for product in products:
        result.append({
            'id': product.id,
            'name': product.name,
            'article': product.article,
            'group': product.group.name if product.group else '',
            'measure': product.measure.short_name if product.measure else 'шт',
            'current_quantity': product.current_quantity
        })

    return jsonify(result)


@app.route('/api/cells/search')
@login_required
def search_cells():
    """API для поиска ячеек"""
    query = request.args.get('q', '')

    if not query:
        return jsonify([])

    cells = Cell.query.join(Shelf).join(Line).join(Warehouse).filter(
        (Cell.number.contains(query)) |
        (Shelf.number.contains(query)) |
        (Line.number.contains(query)) |
        (Warehouse.name.ilike(f'%{query}%'))
    ).limit(10).all()

    result = []
    for cell in cells:
        shelf = cell.shelf
        line = shelf.line if shelf else None
        warehouse = line.warehouse if line else None

        result.append({
            'id': cell.id,
            'name': f"Ячейка {cell.number}",
            'full_location': f"{warehouse.name if warehouse else 'Склад'} - Линия {line.number if line else '?'} - Стеллаж {shelf.number if shelf else '?'} - Ячейка {cell.number}",
            'load': cell.current_load,
            'capacity': cell.capacity,
            'available_space': 100 - (cell.current_load or 0)
        })

    return jsonify(result)


@app.route('/api/product/<int:product_id>/placements')
@login_required
def get_product_placements(product_id):
    """API для получения размещений товара"""
    placements = Placement.query.filter_by(product_id=product_id).all()

    result = []
    for placement in placements:
        cell = Cell.query.get(placement.cell_id)
        shelf = cell.shelf if cell else None
        line = shelf.line if shelf else None
        warehouse = line.warehouse if line else None

        result.append({
            'cell_id': placement.cell_id,
            'quantity': placement.quantity,
            'location': f"{warehouse.name if warehouse else 'Склад'} - Л{line.number if line else '?'}-С{shelf.number if shelf else '?'}-Я{cell.number if cell else '?'}",
            'last_updated': placement.last_updated.strftime('%d.%m.%Y %H:%M')
        })

    return jsonify(result)


@app.route('/operations/<int:operation_id>/delete', methods=['POST'])
@login_required
def delete_operation(operation_id):
    """Удаление операции (только для админов)"""
    if current_user.role != 'admin':
        flash('Доступ запрещен', 'danger')
        return redirect(url_for('operations'))

    operation = Operation.query.get_or_404(operation_id)

    try:
        db.session.delete(operation)
        db.session.commit()
        flash('Операция удалена', 'success')
    except Exception as e:
        db.session.rollback()
        flash(f'Ошибка при удалении операции: {str(e)}', 'danger')

    return redirect(url_for('operations'))


def create_test_placements():
    """Создание тестовых размещений товаров"""
    with app.app_context():
        Placement.query.delete()

        products = Product.query.all()
        cells = Cell.query.all()

        if not products or not cells:
            print("Нет товаров или ячеек для создания размещений")
            return

        print(f"Создание размещений для {len(products)} товаров в {len(cells)} ячейках...")

        created_placements = 0

        for product in products:
            num_placements = random.randint(1, 3)

            selected_cells = random.sample(cells, min(num_placements, len(cells)))

            for cell in selected_cells:

                quantity = random.randint(1, 50)

                cell_load = cell.current_load or 0
                additional_load = min(quantity, 100 - cell_load)

                placement = Placement(
                    product_id=product.id,
                    cell_id=cell.id,
                    quantity=quantity,
                    last_updated=datetime.now() - timedelta(days=random.randint(0, 30))
                )

                cell.current_load = min(100, cell_load + additional_load)

                db.session.add(placement)
                created_placements += 1

        db.session.commit()
        print(f"Создано {created_placements} размещений товаров")

        empty_cells = Cell.query.filter(Cell.current_load < 10).all()
        for cell in empty_cells:
            cell.current_load = random.randint(10, 40)

        db.session.commit()
        print("Загрузка ячеек обновлена")


def test_operations():
    """Тестирование создания операций"""
    with app.app_context():
        print("Тестирование операций...")

        products = Product.query.all()
        cells = Cell.query.all()
        users = User.query.all()

        if not products or not cells or not users:
            print("Недостаточно данных для тестирования")
            return

        operations = []

        for i in range(20):
            product = random.choice(products)
            user = random.choice(users)
            op_type = random.choice(['incoming', 'outgoing', 'move'])

            if op_type == 'incoming':
                cell = random.choice(cells)
                operation = Operation(
                    operation_type='incoming',
                    product_id=product.id,
                    to_cell_id=cell.id,
                    quantity=random.randint(1, 100),
                    user_id=user.id,
                    notes=f'Тестовый приход товара {product.name}'
                )

            elif op_type == 'outgoing':
                cell = random.choice(cells)
                operation = Operation(
                    operation_type='outgoing',
                    product_id=product.id,
                    from_cell_id=cell.id,
                    quantity=random.randint(1, 50),
                    user_id=user.id,
                    notes=f'Тестовый расход товара {product.name}'
                )

            else:
                from_cell = random.choice(cells)
                to_cell = random.choice([c for c in cells if c.id != from_cell.id])

                operation = Operation(
                    operation_type='move',
                    product_id=product.id,
                    from_cell_id=from_cell.id,
                    to_cell_id=to_cell.id,
                    quantity=random.randint(1, 30),
                    user_id=user.id,
                    notes=f'Тестовое перемещение товара {product.name}'
                )

            operations.append(operation)

        db.session.add_all(operations)
        db.session.commit()

        print(f"Создано {len(operations)} тестовых операций")
        print("\nПримеры созданных операций:")

        for op in operations[:5]:
            product = Product.query.get(op.product_id)
            print(f"  • {op.operation_type}: {product.name} - {op.quantity} шт.")


if __name__ == '__main__':
    with app.app_context():
        db.create_all()
        if not User.query.filter_by(username='admin').first():
            admin = User(
                fullname='Администратор Системы',
                username='admin',
                role='admin'
            )
            admin.set_password('admin123')
            db.session.add(admin)
            user = User(
                fullname='Тестовый пользователь',
                username='user1',
                role='worker'
            )
            user.set_password('user123')
            db.session.add(user)
            db.session.commit()

        if not Product.query.first():
            init_test_data()
        if not Operation.query.first():
            test_operations()
        if not Placement.query.first():
            create_test_placements()

    app.run("127.0.0.1", 8080, debug=True)
