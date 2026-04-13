import sqlite3
import json
from datetime import datetime, timedelta
from contextlib import contextmanager

DATABASE = 'bookings.db'


@contextmanager
def get_db():
    """Контекстный менеджер для работы с БД"""
    conn = sqlite3.connect(DATABASE)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


def init_db():
    """Инициализация базы данных"""
    with get_db() as conn:
        cursor = conn.cursor()

        # Таблица для бронирований
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS bookings (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                booking_date TEXT NOT NULL,
                booking_time TEXT NOT NULL,
                customer_name TEXT NOT NULL,
                customer_phone TEXT NOT NULL,
                customer_email TEXT,
                duration INTEGER DEFAULT 60,
                guests_count INTEGER DEFAULT 1,
                event_type TEXT DEFAULT 'play',
                comment TEXT,
                status TEXT DEFAULT 'pending',
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                UNIQUE(booking_date, booking_time)
            )
        ''')

        # Таблица для временных слотов (настройка доступности)
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS time_slots (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                slot_date TEXT NOT NULL,
                slot_time TEXT NOT NULL,
                is_available INTEGER DEFAULT 1,
                max_bookings INTEGER DEFAULT 1,
                current_bookings INTEGER DEFAULT 0,
                UNIQUE(slot_date, slot_time)
            )
        ''')

        # Таблица для настроек рабочего времени
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS work_settings (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                day_of_week INTEGER NOT NULL,  -- 0=пн, 6=вс
                start_time TEXT NOT NULL,
                end_time TEXT NOT NULL,
                is_work_day INTEGER DEFAULT 1,
                slot_duration INTEGER DEFAULT 60
            )
        ''')

        # Таблица для особых дат (праздники, выходные)
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS special_dates (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                date TEXT NOT NULL UNIQUE,
                is_work_day INTEGER DEFAULT 0,
                start_time TEXT,
                end_time TEXT,
                description TEXT
            )
        ''')

        # Инициализация настроек по умолчанию, если таблица пуста
        cursor.execute("SELECT COUNT(*) FROM work_settings")
        if cursor.fetchone()[0] == 0:
            default_settings = [
                (0, '11:00', '20:00', 1, 60),  # Пн
                (1, '11:00', '20:00', 1, 60),  # Вт
                (2, '11:00', '20:00', 1, 60),  # Ср
                (3, '11:00', '20:00', 1, 60),  # Чт
                (4, '11:00', '20:00', 1, 60),  # Пт
                (5, '11:00', '20:00', 1, 60),  # Сб
                (6, '11:00', '20:00', 1, 60),  # Вс
            ]
            cursor.executemany(
                "INSERT INTO work_settings (day_of_week, start_time, end_time, is_work_day, slot_duration) VALUES (?, ?, ?, ?, ?)",
                default_settings
            )


def create_booking(booking_data):
    """Создание нового бронирования"""
    with get_db() as conn:
        cursor = conn.cursor()

        # Проверяем, не занято ли время
        cursor.execute('''
            SELECT COUNT(*) FROM bookings 
            WHERE booking_date = ? AND booking_time = ? AND status != 'cancelled'
        ''', (booking_data['booking_date'], booking_data['booking_time']))

        if cursor.fetchone()[0] > 0:
            return {'success': False, 'error': 'Это время уже занято'}

        # Создаем бронирование со статусом 'pending' (в ожидании)
        cursor.execute('''
            INSERT INTO bookings (
                booking_date, booking_time, customer_name, customer_phone, 
                customer_email, duration, guests_count, event_type, comment, status
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ''', (
            booking_data['booking_date'],
            booking_data['booking_time'],
            booking_data['customer_name'],
            booking_data['customer_phone'],
            booking_data.get('customer_email', ''),
            booking_data.get('duration', 60),
            booking_data.get('guests_count', 1),
            booking_data.get('event_type', 'play'),
            booking_data.get('comment', ''),
            'pending'  # ← Новый статус по умолчанию
        ))

        booking_id = cursor.lastrowid

        # Обновляем счетчик бронирований в слоте
        cursor.execute('''
            INSERT INTO time_slots (slot_date, slot_time, is_available, max_bookings, current_bookings)
            VALUES (?, ?, 1, 1, 1)
            ON CONFLICT(slot_date, slot_time) DO UPDATE SET
                current_bookings = current_bookings + 1,
                is_available = CASE WHEN current_bookings + 1 >= max_bookings THEN 0 ELSE 1 END
        ''', (booking_data['booking_date'], booking_data['booking_time']))

        return {'success': True, 'booking_id': booking_id}

def get_available_slots(date):
    """Получить доступные слоты на определенную дату"""
    with get_db() as conn:
        cursor = conn.cursor()

        # Проверяем, является ли дата рабочей
        date_obj = datetime.strptime(date, '%Y-%m-%d')
        day_of_week = date_obj.weekday()

        # Проверяем особые даты
        cursor.execute("SELECT * FROM special_dates WHERE date = ?", (date,))
        special = cursor.fetchone()

        if special:
            if special['is_work_day'] == 0:
                return []
            start_time = special['start_time'] or '11:00'
            end_time = special['end_time'] or '20:00'
        else:
            # Получаем настройки для дня недели
            cursor.execute("SELECT * FROM work_settings WHERE day_of_week = ?", (day_of_week,))
            settings = cursor.fetchone()

            if not settings or settings['is_work_day'] == 0:
                return []

            start_time = settings['start_time']
            end_time = settings['end_time']
            slot_duration = settings['slot_duration']

        # Генерируем слоты
        slots = []
        start_hour, start_min = map(int, start_time.split(':'))
        end_hour, end_min = map(int, end_time.split(':'))

        current = datetime(date_obj.year, date_obj.month, date_obj.day, start_hour, start_min)
        end = datetime(date_obj.year, date_obj.month, date_obj.day, end_hour, end_min)

        while current < end:
            slot_time = current.strftime('%H:%M')

            # Проверяем, свободен ли слот
            cursor.execute('''
                SELECT current_bookings, max_bookings FROM time_slots 
                WHERE slot_date = ? AND slot_time = ?
            ''', (date, slot_time))

            slot_info = cursor.fetchone()

            if not slot_info or slot_info['current_bookings'] < slot_info['max_bookings']:
                slots.append({
                    'time': slot_time,
                    'available': True,
                    'duration': slot_duration if 'slot_duration' in locals() else 60
                })
            else:
                slots.append({
                    'time': slot_time,
                    'available': False,
                    'duration': slot_duration if 'slot_duration' in locals() else 60
                })

            current = current + timedelta(minutes=slot_duration if 'slot_duration' in locals() else 60)

        return slots


def get_bookings_by_date(date):
    """Получить все бронирования на дату"""
    with get_db() as conn:
        cursor = conn.cursor()
        cursor.execute('''
            SELECT * FROM bookings 
            WHERE booking_date = ? AND status != 'cancelled'
            ORDER BY booking_time
        ''', (date,))
        return [dict(row) for row in cursor.fetchall()]


def cancel_booking(booking_id, phone):
    """Отмена бронирования"""
    with get_db() as conn:
        cursor = conn.cursor()

        # Проверяем, существует ли бронирование и правильный ли телефон
        cursor.execute('''
            SELECT * FROM bookings WHERE id = ? AND customer_phone = ? AND status != 'cancelled'
        ''', (booking_id, phone))

        booking = cursor.fetchone()
        if not booking:
            return {'success': False, 'error': 'Бронирование не найдено или неверный номер телефона'}

        # Отменяем бронирование
        cursor.execute('''
            UPDATE bookings SET status = 'cancelled' WHERE id = ?
        ''', (booking_id,))

        # Обновляем слот
        cursor.execute('''
            UPDATE time_slots 
            SET current_bookings = current_bookings - 1,
                is_available = 1
            WHERE slot_date = ? AND slot_time = ?
        ''', (booking['booking_date'], booking['booking_time']))

        return {'success': True}


def get_all_bookings():
    """Получить все активные бронирования"""
    with get_db() as conn:
        cursor = conn.cursor()
        cursor.execute('''
            SELECT * FROM bookings 
            WHERE status != 'cancelled' 
            ORDER BY booking_date, booking_time
        ''')
        return [dict(row) for row in cursor.fetchall()]


def add_special_date(date, is_work_day, start_time=None, end_time=None, description=''):
    """Добавить особую дату (выходной или праздничный рабочий день)"""
    with get_db() as conn:
        cursor = conn.cursor()
        cursor.execute('''
            INSERT OR REPLACE INTO special_dates (date, is_work_day, start_time, end_time, description)
            VALUES (?, ?, ?, ?, ?)
        ''', (date, 1 if is_work_day else 0, start_time, end_time, description))
        return {'success': True}


def update_work_settings(day_of_week, start_time, end_time, is_work_day, slot_duration=60):
    """Обновить настройки рабочего дня"""
    with get_db() as conn:
        cursor = conn.cursor()
        cursor.execute('''
            INSERT OR REPLACE INTO work_settings (day_of_week, start_time, end_time, is_work_day, slot_duration)
            VALUES (?, ?, ?, ?, ?)
        ''', (day_of_week, start_time, end_time, 1 if is_work_day else 0, slot_duration))
        return {'success': True}