from flask import Flask, request, jsonify, render_template, redirect, url_for
from flask_cors import CORS
from database import (
    init_db, create_booking, get_available_slots,
    get_bookings_by_date, cancel_booking, get_all_bookings,
    add_special_date, update_work_settings, get_db
)
from datetime import datetime
import os

app = Flask(__name__)
CORS(app)

# Инициализация базы данных
init_db()


# ==================== ОСНОВНЫЕ СТРАНИЦЫ ====================

@app.route('/')
def index():
    """Главная страница"""
    return render_template('index.html')


@app.route('/about.html')
def about():
    return render_template('about.html')


@app.route('/contacts.html')
def contacts():
    return render_template('contacts.html')


@app.route('/location.html')
def location():
    return render_template('location.html')


@app.route('/schedule.html')
def schedule():
    return render_template('schedule.html')


@app.route('/services.html')
def services():
    return render_template('services.html')


# ==================== СТРАНИЦЫ БРОНИРОВАНИЯ ====================

@app.route('/booking')
def booking_page():
    """Страница бронирования"""
    return render_template('booking.html')


@app.route('/my-bookings')
def my_bookings_page():
    """Страница моих бронирований"""
    return render_template('my_bookings.html')


@app.route('/admin')
def admin_page():
    """Админ панель"""
    return render_template('admin.html')


# ==================== API ЭНДПОИНТЫ ====================

@app.route('/api/available-slots', methods=['GET'])
def api_available_slots():
    """Получить доступные слоты на дату"""
    date = request.args.get('date')
    if not date:
        return jsonify({'error': 'Date required'}), 400

    slots = get_available_slots(date)
    return jsonify(slots)


@app.route('/api/book', methods=['POST'])
def api_book():
    """Создать бронирование"""
    data = request.json
    result = create_booking(data)
    return jsonify(result)


@app.route('/api/my-bookings', methods=['GET'])
def api_my_bookings():
    """Получить бронирования по телефону"""
    phone = request.args.get('phone')
    if not phone:
        return jsonify([])

    with get_db() as conn:
        cursor = conn.cursor()
        cursor.execute('''
            SELECT * FROM bookings 
            WHERE customer_phone = ? 
            ORDER BY booking_date DESC, booking_time DESC
        ''', (phone,))
        return jsonify([dict(row) for row in cursor.fetchall()])


@app.route('/api/cancel-booking', methods=['POST'])
def api_cancel_booking():
    """Отменить бронирование"""
    data = request.json
    result = cancel_booking(data.get('booking_id'), data.get('phone'))
    return jsonify(result)


@app.route('/api/all-bookings', methods=['GET'])
def api_all_bookings():
    """Все бронирования (для админа)"""
    bookings = get_all_bookings()
    return jsonify(bookings)


@app.route('/api/add-special-date', methods=['POST'])
def api_add_special_date():
    """Добавить особую дату"""
    data = request.json
    result = add_special_date(
        data['date'],
        data['is_work_day'],
        data.get('start_time'),
        data.get('end_time'),
        data.get('description', '')
    )
    return jsonify(result)


@app.route('/api/update-work-settings', methods=['POST'])
def api_update_work_settings():
    """Обновить настройки рабочего дня"""
    data = request.json
    result = update_work_settings(
        data['day_of_week'],
        data['start_time'],
        data['end_time'],
        data['is_work_day'],
        data.get('slot_duration', 60)
    )
    return jsonify(result)


@app.route('/api/work-settings', methods=['GET'])
def api_work_settings():
    """Получить настройки рабочей недели"""
    with get_db() as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT * FROM work_settings ORDER BY day_of_week")
        return jsonify([dict(row) for row in cursor.fetchall()])


@app.route('/api/special-dates', methods=['GET'])
def api_special_dates():
    """Получить список особых дат"""
    with get_db() as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT * FROM special_dates ORDER BY date")
        return jsonify([dict(row) for row in cursor.fetchall()])


# Добавьте после других API эндпоинтов

@app.route('/api/update-booking-status', methods=['POST'])
def api_update_booking_status():
    """Обновить статус бронирования (для админа)"""
    data = request.json
    booking_id = data.get('booking_id')
    new_status = data.get('status')

    if not booking_id or not new_status:
        return jsonify({'error': 'Не указан ID бронирования или статус'}), 400

    if new_status not in ['pending', 'confirmed', 'cancelled']:
        return jsonify({'error': 'Некорректный статус'}), 400

    with get_db() as conn:
        cursor = conn.cursor()

        # Проверяем, существует ли бронирование
        cursor.execute("SELECT * FROM bookings WHERE id = ?", (booking_id,))
        booking = cursor.fetchone()

        if not booking:
            return jsonify({'error': 'Бронирование не найдено'}), 404

        # Обновляем статус
        cursor.execute('''
            UPDATE bookings 
            SET status = ? 
            WHERE id = ?
        ''', (new_status, booking_id))

        # Если статус меняется на cancelled, освобождаем слот
        if new_status == 'cancelled' and booking['status'] != 'cancelled':
            cursor.execute('''
                UPDATE time_slots 
                SET current_bookings = current_bookings - 1,
                    is_available = 1
                WHERE slot_date = ? AND slot_time = ?
            ''', (booking['booking_date'], booking['booking_time']))

        # Если статус меняется с cancelled на confirmed, занимаем слот обратно
        if new_status == 'confirmed' and booking['status'] == 'cancelled':
            cursor.execute('''
                UPDATE time_slots 
                SET current_bookings = current_bookings + 1,
                    is_available = CASE WHEN current_bookings + 1 >= max_bookings THEN 0 ELSE 1 END
                WHERE slot_date = ? AND slot_time = ?
            ''', (booking['booking_date'], booking['booking_time']))

        return jsonify({'success': True, 'message': f'Статус изменен на {new_status}'})


@app.route('/api/booking/<int:booking_id>', methods=['GET'])
def api_get_booking(booking_id):
    """Получить детали конкретного бронирования"""
    with get_db() as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT * FROM bookings WHERE id = ?", (booking_id,))
        booking = cursor.fetchone()

        if not booking:
            return jsonify({'error': 'Бронирование не найдено'}), 404

        return jsonify(dict(booking))


@app.route('/api/delete-booking', methods=['POST'])
def api_delete_booking():
    """Удалить бронирование (для админа)"""
    data = request.json
    booking_id = data.get('booking_id')

    if not booking_id:
        return jsonify({'error': 'Не указан ID бронирования'}), 400

    with get_db() as conn:
        cursor = conn.cursor()

        # Получаем информацию о бронировании перед удалением
        cursor.execute("SELECT * FROM bookings WHERE id = ?", (booking_id,))
        booking = cursor.fetchone()

        if not booking:
            return jsonify({'error': 'Бронирование не найдено'}), 404

        # Если бронирование было активным, освобождаем слот
        if booking['status'] != 'cancelled':
            cursor.execute('''
                UPDATE time_slots 
                SET current_bookings = current_bookings - 1,
                    is_available = 1
                WHERE slot_date = ? AND slot_time = ?
            ''', (booking['booking_date'], booking['booking_time']))

        # Удаляем бронирование
        cursor.execute("DELETE FROM bookings WHERE id = ?", (booking_id,))

        return jsonify({'success': True, 'message': 'Бронирование удалено'})


if __name__ == '__main__':
    app.run(debug=True, host='0.0.0.0', port=5000)