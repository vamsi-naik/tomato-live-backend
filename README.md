# Tomato Live – Order Dispatch and Live Tracking Backend

## Overview

Tomato Live is a backend application built using Python and FastAPI for managing food orders, assigning delivery riders, and tracking deliveries in real time.

The application uses PostgreSQL to store application data and Redis to manage rider locations and dispatch operations.

## Technology Stack

- Python – Backend programming
- FastAPI – REST API development
- PostgreSQL – Database management
- Redis – Rider location storage and dispatch queue
- SQLAlchemy – Database operations
- JWT – Authentication
- Server-Sent Events (SSE) – Live order updates
- Pytest – Automated testing

## Key Features

- Role-based authentication for customers, restaurants, riders, and administrators.
- Order creation with idempotency support.
- Order status validation and state management.
- Rider location updates and nearby rider search.
- Automatic rider dispatch with time-limited offers.
- Prevention of duplicate rider assignments using database transactions and locking.
- Payment webhook signature verification.
- Protection against replayed payment events.
- Live order tracking through server-sent events.
- Database-grounded support responses.
- Automated tests for important application logic.

## Project Structure

```text
tomato-live-backend/
│
├── app/
│   ├── main.py
│   ├── config.py
│   ├── db.py
│   ├── models.py
│   ├── schemas.py
│   ├── security.py
│   ├── logic.py
│   ├── queue.py
│   └── dispatch.py
│
├── tests/
│   ├── test_smoke.py
│   ├── test_logic.py
│   └── test_schemas.py
│
├── scripts/
│   └── simulator.py
│
├── Dockerfile
├── docker-compose.yml
├── requirements.txt
├── pytest.ini
├── .env.example
├── generate_signature.py
├── README.md
└── ARCHITECTURE.md
```

## How It Works

1. A customer creates an order.
2. The payment webhook is verified.
3. The restaurant prepares the order and marks it ready.
4. The dispatch system searches for nearby available riders.
5. A suitable rider receives an offer.
6. The rider accepts the offer and gets assigned to the order.
7. Customers can receive live delivery updates.

## Installation and Setup

### 1. Clone the repository

```bash
git clone https://github.com/YOUR-USERNAME/tomato-live-backend.git
cd tomato-live-backend
```

### 2. Create a virtual environment

```bash
python -m venv venv
```

Activate it on Windows:

```powershell
venv\Scripts\activate
```

### 3. Install dependencies

```bash
pip install -r requirements.txt
```

### 4. Configure environment variables

Create a `.env` file using `.env.example` as a reference.

Configure the PostgreSQL database, Redis connection, JWT secret, and webhook secret.

### 5. Start the application

```bash
uvicorn app.main:app --reload
```

## API Documentation

After starting the application, open:

- Swagger UI: http://127.0.0.1:8000/docs
- ReDoc: http://127.0.0.1:8000/redoc

## Running Tests

Run the automated tests using:

```bash
pytest -q
```

## Dispatch Simulation

The project includes a simulator for generating rider and order activity.

```bash
python scripts/simulator.py
```

Configure the required database, Redis, and environment settings before running the simulator.

## Reliability and Security

The application uses database transactions, row-level locking, idempotency checks, role-based access control, and payment webhook signature verification to improve reliability and security.

## Future Improvements

- Add comprehensive integration and concurrency tests.
- Improve queue durability and failure recovery.
- Introduce a more advanced ETA calculation system.
- Add production monitoring and performance metrics.

## Author

Developed as a backend engineering assignment using Python, FastAPI, PostgreSQL, and Redis.
