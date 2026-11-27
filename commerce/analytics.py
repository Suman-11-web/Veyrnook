"""Seller reports derived from orders, expense entries and option-level inventory."""
import csv
import json
from datetime import date, timedelta
from decimal import Decimal

from django.contrib import messages
from django.core.exceptions import BadRequest
from django.db import transaction
from django.db.models import F, Q, Sum
from django.db.models.functions import Lower, TruncDate
from django.http import HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_http_methods, require_POST

from .inventory import stock_values
from .models import Expense, Order, Product
from .staff_auth import audit, seller_required, staff_account
from .values import CURRENCIES, currency_amount, money


def monthly_figures(user):
    today = timezone.localdate()
    period = {"created_at__year": today.year, "created_at__month": today.month}
    sales = (Order.objects.filter(seller=user, payment_status="paid", **period).exclude(status="cancelled")
             .values_list("currency_code").annotate(amount=Sum("total_paise")))
    costs = (Expense.objects.filter(seller=user, expense_date__year=today.year, expense_date__month=today.month)
             .values_list("currency_code").annotate(amount=Sum("amount_paise")))
    return dict(sales), dict(costs)


def product_ranking(user):
    return (Product.objects.filter(seller=user).exclude(status="archived")
            .annotate(units_sold=Sum("order_items__quantity", filter=~Q(order_items__order__status="cancelled"), default=0))
            .order_by("-units_sold", "name"))


def open_orders(user):
    return user.orders.filter(status__in=["pending", "processing", "shipped"])


def low_inventory(user):
    return user.products.exclude(status="archived").filter(inventory__lte=F("low_stock_at")).order_by("inventory", "name")


@seller_required
def seller_dashboard(request):
    user = staff_account(request)
    today = timezone.localdate()
    sales, costs = monthly_figures(user)
    values = {r["currency_code"]: r["value"] for r in stock_values(user)}
    codes = sorted(sales.keys() | costs.keys() | values.keys()) or ["INR"]
    metrics = [{"currency_code": code, "revenue": sales.get(code, 0), "expenses": costs.get(code, 0),
                "profit": sales.get(code, 0) - costs.get(code, 0), "stock_value": values.get(code, 0)} for code in codes]
    currency = request.GET.get("currency", "INR").upper()
    if currency not in codes:
        currency = "INR" if "INR" in codes else codes[0]
    daily = dict(user.orders.filter(currency_code=currency, payment_status="paid",
                                    created_at__date__range=(today - timedelta(days=6), today))
                 .exclude(status="cancelled").annotate(day=TruncDate("created_at")).values_list("day").annotate(total=Sum("total_paise")))
    chart = []
    for offset in range(6, -1, -1):
        day = today - timedelta(days=offset)
        chart.append({"day": day.strftime("%a"), "date": day.isoformat(), "value": daily.get(day, 0)})
    scale = max(1, *(row["value"] for row in chart))
    path = "M" + " L".join(f"{i * 100},{92 - row['value'] / scale * 78:.2f}" for i, row in enumerate(chart))
    return render(request, "dashboard.html", {
        "stats": {"pending_orders": open_orders(user).count(), "product_count": user.products.exclude(status="archived").count()},
        "low_stock": low_inventory(user)[:5], "recent_orders": user.orders.order_by("-created_at")[:5],
        "top_products": product_ranking(user).filter(units_sold__gt=0)[:4], "chart_path": path, "sales_chart": chart,
        "currency_metrics": metrics, "metric_codes": codes, "chart_currency": currency, "today": today.isoformat(),
    })


@seller_required
@require_http_methods(["GET", "POST"])
def expenses(request):
    user = staff_account(request)
    if request.method == "POST":
        data = request.POST
        title = data.get("title", "").strip()
        category = data.get("category", "Other").strip()
        currency = data.get("currency_code", "INR").upper()
        amount = currency_amount(data.get("amount"))
        try:
            expense_date = date.fromisoformat(data.get("expense_date") or timezone.localdate().isoformat())
            if not title or len(title) > 120 or not category or len(category) > 60 or amount is None or currency not in CURRENCIES:
                raise ValueError
        except ValueError:
            messages.error(request, "Check the expense description, category, date, currency and amount.")
        else:
            with transaction.atomic():
                expense = user.expenses.create(title=title, category=category, currency_code=currency,
                                               amount_paise=amount, expense_date=expense_date)
                audit(request, "expense.created", "expense", expense.pk, title)
            messages.success(request, "Expense recorded.")
        return redirect("expenses")
    return render(request, "expenses.html", {"expenses": user.expenses.order_by("-expense_date", "-pk"),
        "totals_by_currency": user.expenses.values("currency_code").annotate(total=Sum("amount_paise")).order_by("currency_code"),
        "currencies": CURRENCIES})


@seller_required
@require_POST
def delete_expense(request, expense_id):
    expense = get_object_or_404(Expense, pk=expense_id, seller=staff_account(request))
    expense.delete()
    messages.success(request, "Expense removed.")
    return redirect("expenses")


@seller_required
def customers(request):
    user = staff_account(request)
    orders = user.orders.annotate(email_key=Lower("customer_email")).order_by("-created_at", "-pk")
    people = {}
    for order in orders.values("email_key", "currency_code", "customer_name", "customer_phone", "customer_email",
                               "created_at", "total_paise", "status").iterator():
        key = (order["email_key"], order["currency_code"])
        if key not in people:
            people[key] = {**order, "order_count": 0, "total_spend_paise": 0, "last_order": order["created_at"]}
        people[key]["order_count"] += 1
        if order["status"] != "cancelled":
            people[key]["total_spend_paise"] += order["total_paise"]
    return render(request, "customers.html", {"customers": list(people.values())})


@seller_required
def reports(request):
    user = staff_account(request)
    sales, costs = monthly_figures(user)
    metrics = [{"currency_code": code, "revenue_paise": sales.get(code, 0), "expenses_paise": costs.get(code, 0),
                "profit_paise": sales.get(code, 0) - costs.get(code, 0)} for code in sorted(sales.keys() | costs.keys()) or ["INR"]]
    return render(request, "reports.html", {"stats": {"order_count": user.orders.count(),
        "product_count": user.products.exclude(status="archived").count()}, "products": product_ranking(user)[:8],
        "currency_metrics": metrics})


@seller_required
def export_sales_csv(request):
    response = HttpResponse(content_type="text/csv; charset=utf-8",
                            headers={"Content-Disposition": 'attachment; filename="veyrnook-sales-orders.csv"'})
    response.write("\ufeff")
    writer = csv.writer(response)
    writer.writerow(["order_number", "created_at_utc", "status", "customer_name", "customer_email", "customer_phone",
        "delivery_pincode", "payment_method", "payment_status", "currency", "subtotal", "shipping", "discount", "total", "items"])
    orders = staff_account(request).orders.prefetch_related("items").order_by("-created_at")
    for order in orders.iterator(chunk_size=200):
        prices = [f"{Decimal(getattr(order, key + '_paise')) / 100:.2f}" for key in ("subtotal", "shipping", "discount", "total")]
        items = "; ".join(f"{i.product_name} / {i.variant_label} [{i.sku}] x{i.quantity}" for i in order.items.all())
        fields = [order.order_number, order.created_at.isoformat(), order.status, order.customer_name, order.customer_email,
                  order.customer_phone, order.delivery_pincode, order.payment_method, order.payment_status, order.currency_code, *prices, items]
        writer.writerow(["'" + s if s.lstrip().startswith(("=", "+", "-", "@")) or s.startswith(("\t", "\r")) else s for s in fields])
    return response


@seller_required
@require_http_methods(["GET", "POST"])
def assistant_page(request):
    if request.method == "GET":
        return render(request, "assistant.html")
    if request.content_type == "application/json":
        try:
            payload = json.loads(request.body)
            if not isinstance(payload, dict):
                raise ValueError
        except (ValueError, UnicodeError):
            raise BadRequest
    else:
        payload = request.POST
    query = payload.get("message", "")
    if not isinstance(query, str) or len(query) > 300:
        raise BadRequest
    query = query.lower()
    user = staff_account(request)
    if any(word in query for word in ("profit", "revenue", "sales", "month", "expense")):
        sales, costs = monthly_figures(user)
        amounts = [f"{code} paid sales {money(sales.get(code), code)}, expenses {money(costs.get(code), code)}, "
                   f"net {money(sales.get(code, 0) - costs.get(code, 0), code)}" for code in sorted(sales.keys() | costs.keys()) or ["INR"]]
        answer = "This month: " + ". ".join(amounts) + "."
    elif any(word in query for word in ("stock", "inventory", "restock")):
        rows = [f"{p.name} ({p.inventory} left)" for p in low_inventory(user)[:5]]
        answer = "Low stock: " + ", ".join(rows) + "." if rows else "Every product is above its low-stock threshold."
    elif any(word in query for word in ("order", "pending", "ship")):
        answer = f"{open_orders(user).count()} open orders are awaiting fulfillment."
    else:
        answer = "Ask about paid sales, expenses, low stock or open orders."
    return JsonResponse({"answer": answer})
