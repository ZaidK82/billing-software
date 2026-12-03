from __future__ import annotations

from datetime import datetime
from decimal import Decimal, InvalidOperation
from io import BytesIO
from pathlib import Path
from typing import Any
from xml.sax.saxutils import escape
import math

from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER, TA_LEFT, TA_RIGHT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.lib.utils import ImageReader
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import (
    Image,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)

from app.models.bill import Bill, BillItem
from app.models.business import Business
from app.services.storage import download_business_asset


# ---------------------------------------------------------------------------
# Paths / fonts
# ---------------------------------------------------------------------------

FONT_DIR = Path(__file__).resolve().parent.parent / "fonts"

REGULAR_FONT_PATH = FONT_DIR / "arial.ttf"
BOLD_FONT_PATH = FONT_DIR / "arialbd.ttf"

REGULAR_FONT_NAME = "InvoiceArial"
BOLD_FONT_NAME = "InvoiceArialBold"


def _register_fonts() -> None:
    """Register the bundled Arial fonts used by invoice PDFs."""
    if not REGULAR_FONT_PATH.is_file():
        raise FileNotFoundError(
            f"Invoice PDF font not found: {REGULAR_FONT_PATH}. "
            "Place arial.ttf in backend/app/fonts/."
        )

    if not BOLD_FONT_PATH.is_file():
        raise FileNotFoundError(
            f"Invoice PDF bold font not found: {BOLD_FONT_PATH}. "
            "Place arialbd.ttf in backend/app/fonts/."
        )

    registered_fonts = pdfmetrics.getRegisteredFontNames()

    if REGULAR_FONT_NAME not in registered_fonts:
        pdfmetrics.registerFont(
            TTFont(
                REGULAR_FONT_NAME,
                str(REGULAR_FONT_PATH),
            )
        )

    if BOLD_FONT_NAME not in registered_fonts:
        pdfmetrics.registerFont(
            TTFont(
                BOLD_FONT_NAME,
                str(BOLD_FONT_PATH),
            )
        )


# ---------------------------------------------------------------------------
# Formatting helpers
# ---------------------------------------------------------------------------

def _safe_text(value: Any) -> str:
    """
    Convert database/user content to safe ReportLab text.

    User-entered strings containing ReportLab markup such as <b> are
    escaped so they are rendered as plain text.
    """
    if value is None:
        return ""

    return escape(str(value))


def _clean_text(value: Any) -> str:
    """Return stripped, safely escaped text."""
    return _safe_text(value).strip()


def _decimal(value: Any) -> Decimal:
    """Convert a numeric value safely to Decimal."""
    if value is None:
        return Decimal("0.00")

    if isinstance(value, Decimal):
        return value

    try:
        return Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError):
        return Decimal("0.00")


def _format_money(value: Any) -> str:
    """Format money using Indian-style grouping and trimmed decimals."""
    amount = _decimal(value).quantize(Decimal("0.01"))
    sign = "-" if amount < 0 else ""
    amount = abs(amount)
    integer_part, decimal_part = f"{amount:.2f}".split(".")
    if len(integer_part) > 3:
        last_three = integer_part[-3:]
        remaining = integer_part[:-3]
        groups: list[str] = []
        while len(remaining) > 2:
            groups.insert(0, remaining[-2:])
            remaining = remaining[:-2]
        if remaining:
            groups.insert(0, remaining)
        integer_part = ",".join(groups + [last_three])
    decimal_part = decimal_part.rstrip("0")
    formatted_amount = (
        f"{integer_part}.{decimal_part}"
        if decimal_part
        else integer_part
    )
    return f"{sign}{chr(0x20b9)}{formatted_amount}"


def _format_invoice_number(value: Any) -> str:
    """Format quantities and serial numbers without insignificant zeros."""
    try:
        number = Decimal(str(value))
        if not number.is_finite():
            return _safe_text(value)
        return format(number.normalize(), "f")
    except (InvalidOperation, ValueError, TypeError):
        return _safe_text(value)

def _format_date(value: Any) -> str:
    """Format the invoice creation date."""
    if value is None:
        return ""

    if isinstance(value, datetime):
        return value.strftime("%d-%m-%Y")

    try:
        return value.strftime("%d-%m-%Y")
    except AttributeError:
        return _safe_text(value)


def _paragraph(
    text: str,
    style: ParagraphStyle,
) -> Paragraph:
    """Create a ReportLab Paragraph."""
    return Paragraph(text, style)


def _business_asset_image(
    storage_path: str | None,
    *,
    max_width: float,
    max_height: float,
) -> Image | None:
    """
    Download a private business asset and scale it proportionally.

    Optional business assets should never prevent invoice generation.
    """
    if not storage_path:
        return None

    try:
        image_bytes = download_business_asset(
            storage_path=storage_path,
        )

        image_reader = ImageReader(
            BytesIO(image_bytes)
        )

        image_width, image_height = image_reader.getSize()

        if image_width <= 0 or image_height <= 0:
            return None

        scale = min(
            max_width / image_width,
            max_height / image_height,
        )

        image = Image(
            BytesIO(image_bytes),
            width=image_width * scale,
            height=image_height * scale,
        )

        image.hAlign = "LEFT"

        return image

    except Exception:
        # Logo/signature are optional. PDF generation should continue
        # if an asset cannot be downloaded or decoded.
        return None


def _number_to_words_under_1000(number: int) -> str:
    """Convert an integer from 0 to 999 into English words."""
    ones = [
        "Zero",
        "One",
        "Two",
        "Three",
        "Four",
        "Five",
        "Six",
        "Seven",
        "Eight",
        "Nine",
        "Ten",
        "Eleven",
        "Twelve",
        "Thirteen",
        "Fourteen",
        "Fifteen",
        "Sixteen",
        "Seventeen",
        "Eighteen",
        "Nineteen",
    ]

    tens = [
        "",
        "",
        "Twenty",
        "Thirty",
        "Forty",
        "Fifty",
        "Sixty",
        "Seventy",
        "Eighty",
        "Ninety",
    ]

    if number < 20:
        return ones[number]

    if number < 100:
        remainder = number % 10

        if remainder == 0:
            return tens[number // 10]

        return f"{tens[number // 10]} {ones[remainder]}"

    remainder = number % 100

    if remainder == 0:
        return f"{ones[number // 100]} Hundred"

    return (
        f"{ones[number // 100]} Hundred "
        f"{_number_to_words_under_1000(remainder)}"
    )


def _number_to_words(number: int) -> str:
    """Convert an integer into English words using Indian numbering."""
    if number == 0:
        return "Zero"

    parts: list[str] = []

    crore = number // 10_000_000
    number %= 10_000_000

    lakh = number // 100_000
    number %= 100_000

    thousand = number // 1_000
    number %= 1_000

    if crore:
        parts.append(
            f"{_number_to_words_under_1000(crore)} Crore"
        )

    if lakh:
        parts.append(
            f"{_number_to_words_under_1000(lakh)} Lakh"
        )

    if thousand:
        parts.append(
            f"{_number_to_words_under_1000(thousand)} Thousand"
        )

    if number:
        parts.append(
            _number_to_words_under_1000(number)
        )

    return " ".join(parts)


def _amount_in_words(value: Any) -> str:
    """Convert a monetary amount into invoice-friendly English words."""
    amount = _decimal(value).quantize(Decimal("0.01"))
    amount = abs(amount)

    rupees = int(amount)
    paise = int(
        (amount - Decimal(rupees)) * 100
    )

    words = _number_to_words(rupees)

    if paise:
        return (
            f"{words} Rupees And "
            f"{_number_to_words_under_1000(paise)} Paise Only"
        )

    return f"{words} Only"


def _get_invoice_columns(
    bill: Bill,
) -> list[dict[str, Any]]:
    """
    Return the invoice-column snapshot stored on the bill.

    Historical invoices therefore continue using the column configuration
    that existed when the invoice was created.
    """
    columns = getattr(bill, "invoice_columns", None) or []

    return sorted(
        columns,
        key=lambda column: int(
            column.get("position", 0)
        ),
    )


def _get_item_column_value(
    item: BillItem,
    column: dict[str, Any],
) -> str:
    """Resolve a configured invoice column to a bill-item value."""
    source = column.get("source")
    key = column.get("key")

    if source == "core":
        if key == "sr_no":
            custom_values = (
                getattr(item, "custom_values", None) or {}
            )
            value = custom_values.get("sr_no")
            if value is None or str(value).strip() == "":
                return ""
            return _format_invoice_number(value)

        if key == "item_name":
            return _clean_text(item.item_name) or "Item"

        if key == "quantity":
            return _format_invoice_number(
                item.quantity
                if item.quantity is not None
                else 0
            )

        if key == "unit_price":
            return _format_money(item.unit_price)

        if key == "line_total":
            return _format_money(item.line_total)

        return ""

    custom_values = (
        getattr(item, "custom_values", None) or {}
    )

    value = (
        getattr(item, "unit_name", None)
        if key == "unit" and getattr(item, "unit_name", None)
        else custom_values.get(key)
    )

    if value is None or str(value).strip() == "":
        return "—"

    column_type = column.get("type")

    if column_type == "number":
        return _format_invoice_number(value)

    return _clean_text(value)


# ---------------------------------------------------------------------------
# PDF builder
# ---------------------------------------------------------------------------

def build_invoice_pdf(
    bill: Bill,
    business: Business,
) -> bytes:
    """
    Build an A4 portrait invoice PDF.

    The layout prioritizes readability and uses adaptive vertical density
    for invoices with larger numbers of rows.
    """


    # Read saved appearance settings with safe defaults.
    raw_appearance = (
        getattr(bill, "appearance_settings", None) or {}
    )

    def appearance_number(
        key: str,
        default: float,
        minimum: float,
        maximum: float,
    ) -> float:
        try:
            value = float(raw_appearance.get(key, default))
        except (TypeError, ValueError):
            value = default

        if not math.isfinite(value):
            value = default

        return max(minimum, min(value, maximum))

    invoice_title_size = appearance_number(
        "invoice_title_size", 20, 14, 28
    )
    business_name_size = appearance_number(
        "business_name_size", 17, 12, 24
    )
    business_details_size = appearance_number(
        "business_details_size", 9, 7, 14
    )
    customer_title_size = appearance_number(
        "customer_title_size", 8.5, 7, 14
    )
    table_text_size = appearance_number(
        "table_text_size", 9, 7, 13
    )
    customer_name_size = appearance_number(
        "customer_name_size", 10, 7, 16
    )
    customer_details_size = appearance_number(
        "customer_details_size", 9, 7, 14
    )
    logo_width_mm = appearance_number(
        "logo_width_mm", 45, 15, 65
    )
    logo_height_mm = appearance_number(
        "logo_height_mm", 25, 10, 40
    )
    signature_width_mm = appearance_number(
        "signature_width_mm", 45, 15, 65
    )
    signature_height_mm = appearance_number(
        "signature_height_mm", 25, 10, 40
    )


    _register_fonts()

    buffer = BytesIO()

    # -----------------------------------------------------------------------
    # Invoice density
    # -----------------------------------------------------------------------
    #
    # We reduce spacing before reducing font sizes. This keeps text readable
    # while allowing normal and moderately long invoices to fit more
    # efficiently on one page.
    # -----------------------------------------------------------------------

    bill_items = sorted(
        bill.items or [],
        key=lambda item: item.position,
    )
    item_count = len(bill_items)

    if item_count <= 5:
        density = "normal"
    elif item_count <= 10:
        density = "compact"
    else:
        density = "dense"

    if density == "normal":
        section_gap = 5 * mm
        table_body_padding = 6
        table_header_padding = 7
        amount_words_gap = 7 * mm
        terms_gap = 7 * mm
        signature_gap = 5 * mm
    elif density == "compact":
        section_gap = 4 * mm
        table_body_padding = 4
        table_header_padding = 5
        amount_words_gap = 5 * mm
        terms_gap = 5 * mm
        signature_gap = 4 * mm
    else:
        section_gap = 3 * mm
        table_body_padding = 3
        table_header_padding = 4
        amount_words_gap = 4 * mm
        terms_gap = 4 * mm
        signature_gap = 3 * mm

    # Reduce table typography for dense invoices while
    # respecting the user's selected appearance size.
    if density == "dense":
        effective_table_text_size = min(table_text_size, 7.2)
    elif density == "compact":
        effective_table_text_size = min(table_text_size, 8)
    else:
        effective_table_text_size = table_text_size

    # -----------------------------------------------------------------------
    # Document
    # -----------------------------------------------------------------------

    if density == "dense":
        page_side_margin = 10 * mm
        page_vertical_margin = 9 * mm
    elif density == "compact":
        page_side_margin = 12 * mm
        page_vertical_margin = 11 * mm
    else:
        page_side_margin = 16 * mm
        page_vertical_margin = 15 * mm

    document = SimpleDocTemplate(
        buffer,
        pagesize=A4,
        rightMargin=page_side_margin,
        leftMargin=page_side_margin,
        topMargin=page_vertical_margin,
        bottomMargin=page_vertical_margin,
        title=f"Invoice {_clean_text(bill.invoice_number)}",
        author=_clean_text(business.name),
        subject="Invoice",
    )

    content_width = (
        A4[0]
        - document.leftMargin
        - document.rightMargin
    )

    # -----------------------------------------------------------------------
    # Styles
    # -----------------------------------------------------------------------

    styles = getSampleStyleSheet()

    business_name_style = ParagraphStyle(
        "InvoiceBusinessName",
        parent=styles["Normal"],
        fontName=BOLD_FONT_NAME,
        fontSize=business_name_size,
        leading=business_name_size * 1.25,
        textColor=colors.HexColor("#111827"),
        alignment=TA_LEFT,
        spaceAfter=3,
    )

    business_details_style = ParagraphStyle(
        "InvoiceBusinessDetails",
        parent=styles["Normal"],
        fontName=REGULAR_FONT_NAME,
        fontSize=business_details_size,
        leading=business_details_size * 1.35,
        textColor=colors.HexColor("#4B5563"),
        alignment=TA_LEFT,
    )

    invoice_title_style = ParagraphStyle(
        "InvoiceTitle",
        parent=styles["Normal"],
        fontName=BOLD_FONT_NAME,
        fontSize=invoice_title_size,
        leading=invoice_title_size * 1.15,
        textColor=colors.HexColor("#1F2937"),
        alignment=TA_CENTER,
    )

    invoice_meta_label_style = ParagraphStyle(
        "InvoiceMetaLabel",
        parent=styles["Normal"],
        fontName=BOLD_FONT_NAME,
        fontSize=table_text_size,
        leading=table_text_size * 1.25,
        textColor=colors.HexColor("#374151"),
        alignment=TA_LEFT,
    )

    invoice_meta_value_style = ParagraphStyle(
        "InvoiceMetaValue",
        parent=styles["Normal"],
        fontName=REGULAR_FONT_NAME,
        fontSize=table_text_size,
        leading=table_text_size * 1.3,
        textColor=colors.HexColor("#111827"),
        alignment=TA_LEFT,
    )

    bill_to_title_style = ParagraphStyle(
        "InvoiceBillToTitle",
        parent=styles["Normal"],
        fontName=BOLD_FONT_NAME,
        fontSize=customer_title_size,
        leading=customer_title_size * 1.3,
        textColor=colors.HexColor("#1F2937"),
        alignment=TA_LEFT,
        spaceAfter=3,
    )

    customer_style = ParagraphStyle(
        "InvoiceCustomer",
        parent=styles["Normal"],
        fontName=REGULAR_FONT_NAME,
        fontSize=customer_details_size,
        leading=customer_details_size * 1.4,
        textColor=colors.HexColor("#111827"),
    )

    customer_name_style = ParagraphStyle(
        "InvoiceCustomerName",
        parent=customer_style,
        fontName=BOLD_FONT_NAME,
        fontSize=customer_name_size,
        leading=customer_name_size * 1.3,
        spaceAfter=1,
    )

    table_header_style = ParagraphStyle(
        "InvoiceTableHeader",
        parent=styles["Normal"],
        fontName=BOLD_FONT_NAME,
        fontSize=effective_table_text_size,
        leading=effective_table_text_size * 1.15,
        textColor=colors.white,
        alignment=TA_LEFT,
    )

    table_header_right_style = ParagraphStyle(
        "InvoiceTableHeaderRight",
        parent=table_header_style,
        alignment=TA_RIGHT,
    )

    table_header_center_style = ParagraphStyle(
        "InvoiceTableHeaderCenter",
        parent=table_header_style,
        alignment=TA_CENTER,
    )

    item_style = ParagraphStyle(
        "InvoiceItem",
        parent=styles["Normal"],
        fontName=REGULAR_FONT_NAME,
        fontSize=effective_table_text_size,
        leading=effective_table_text_size * 1.2,
        textColor=colors.HexColor("#111827"),
        alignment=TA_LEFT,
    )

    item_right_style = ParagraphStyle(
        "InvoiceItemRight",
        parent=item_style,
        alignment=TA_RIGHT,
    )

    item_center_style = ParagraphStyle(
        "InvoiceItemCenter",
        parent=item_style,
        alignment=TA_CENTER,
    )

    total_label_style = ParagraphStyle(
        "InvoiceTotalLabel",
        parent=styles["Normal"],
        fontName=BOLD_FONT_NAME,
        fontSize=9,
        leading=12,
        textColor=colors.HexColor("#374151"),
        alignment=TA_RIGHT,
    )

    subtotal_value_style = ParagraphStyle(
        "InvoiceSubtotalValue",
        parent=styles["Normal"],
        fontName=REGULAR_FONT_NAME,
        fontSize=9,
        leading=12,
        textColor=colors.HexColor("#111827"),
        alignment=TA_RIGHT,
    )

    total_value_style = ParagraphStyle(
        "InvoiceTotalValue",
        parent=styles["Normal"],
        fontName=BOLD_FONT_NAME,
        fontSize=11,
        leading=14,
        textColor=colors.HexColor("#111827"),
        alignment=TA_RIGHT,
    )

    footer_style = ParagraphStyle(
        "InvoiceFooter",
        parent=styles["Normal"],
        fontName=REGULAR_FONT_NAME,
        fontSize=7.5,
        leading=10,
        textColor=colors.HexColor("#6B7280"),
        alignment=TA_CENTER,
    )

    amount_words_label_style = ParagraphStyle(
        "InvoiceAmountWordsLabel",
        parent=styles["Normal"],
        fontName=BOLD_FONT_NAME,
        fontSize=8,
        leading=11,
        textColor=colors.HexColor("#374151"),
        alignment=TA_LEFT,
    )

    amount_words_style = ParagraphStyle(
        "InvoiceAmountWords",
        parent=styles["Normal"],
        fontName=REGULAR_FONT_NAME,
        fontSize=9,
        leading=13,
        textColor=colors.HexColor("#111827"),
        alignment=TA_LEFT,
    )

    terms_title_style = ParagraphStyle(
        "InvoiceTermsTitle",
        parent=styles["Normal"],
        fontName=BOLD_FONT_NAME,
        fontSize=8,
        leading=11,
        textColor=colors.HexColor("#374151"),
        alignment=TA_LEFT,
    )

    terms_style = ParagraphStyle(
        "InvoiceTerms",
        parent=styles["Normal"],
        fontName=REGULAR_FONT_NAME,
        fontSize=8.5,
        leading=12,
        textColor=colors.HexColor("#374151"),
        alignment=TA_LEFT,
    )

    signatory_style = ParagraphStyle(
        "InvoiceSignatory",
        parent=styles["Normal"],
        fontName=BOLD_FONT_NAME,
        fontSize=8,
        leading=10,
        textColor=colors.HexColor("#374151"),
        alignment=TA_CENTER,
    )

    # -----------------------------------------------------------------------
    # Business assets
    # -----------------------------------------------------------------------

    business_logo = _business_asset_image(
        getattr(business, "logo_path", None),
        max_width=logo_width_mm * mm,
        max_height=logo_height_mm * mm,
    )

    business_signature = _business_asset_image(
        getattr(business, "signature_path", None),
        max_width=signature_width_mm * mm,
        max_height=signature_height_mm * mm,
    )

    business_name = _clean_text(business.name) or "Business"

    # -----------------------------------------------------------------------
    # Seller information
    # -----------------------------------------------------------------------

    seller_lines: list[str] = []

    if business.address:
        seller_lines.append(
            _clean_text(business.address)
        )

    location_parts: list[str] = []

    if business.city:
        location_parts.append(
            _clean_text(business.city)
        )

    if business.pincode:
        location_parts.append(
            _clean_text(business.pincode)
        )

    if location_parts:
        seller_lines.append(
            ", ".join(location_parts)
        )

    if business.state:
        seller_lines.append(
            f"State: {_clean_text(business.state)}"
        )

    if business.gstin:
        seller_lines.append(
            f"GSTIN: {_clean_text(business.gstin)}"
        )

    if business.udyam_number:
        seller_lines.append(
            f"Udyam No.: {_clean_text(business.udyam_number)}"
        )

    if business.phone:
        seller_lines.append(
            f"Phone: {_clean_text(business.phone)}"
        )

    if business.email:
        seller_lines.append(
            f"Email: {_clean_text(business.email)}"
        )

    seller_details = "<br/>".join(seller_lines)

    business_block: list[Any] = [
        _paragraph(
            business_name,
            business_name_style,
        )
    ]

    if seller_details:
        business_block.append(
            _paragraph(
                seller_details,
                business_details_style,
            )
        )

    # -----------------------------------------------------------------------
    # Invoice title
    # -----------------------------------------------------------------------

    invoice_title_block = Table(
        [
            [
                _paragraph(
                    "INVOICE",
                    invoice_title_style,
                )
            ]
        ],
        colWidths=[content_width],
        hAlign="CENTER",
    )

    invoice_title_block.setStyle(
        TableStyle(
            [
                ("ALIGN", (0, 0), (-1, -1), "CENTER"),
                ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                ("LEFTPADDING", (0, 0), (-1, -1), 0),
                ("RIGHTPADDING", (0, 0), (-1, -1), 0),
                ("TOPPADDING", (0, 0), (-1, -1), 0),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 0),
            ]
        )
    )

    # -----------------------------------------------------------------------
    # Logo
    # -----------------------------------------------------------------------

    logo_block: list[Any] = []

    if business_logo:
        business_logo.hAlign = "RIGHT"
        logo_block.append(business_logo)

    # Important:
    # No logo means no placeholder. This prevents unnecessary empty
    # vertical space in the header.

    # -----------------------------------------------------------------------
    # Seller + logo row
    # -----------------------------------------------------------------------

    seller_logo_table = Table(
        [
            [
                business_block,
                logo_block,
            ]
        ],
        colWidths=[
            content_width * 0.72,
            content_width * 0.28,
        ],
        hAlign="LEFT",
    )

    seller_logo_table.setStyle(
        TableStyle(
            [
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("ALIGN", (0, 0), (0, 0), "LEFT"),
                ("ALIGN", (1, 0), (1, 0), "RIGHT"),
                ("LEFTPADDING", (0, 0), (-1, -1), 0),
                ("RIGHTPADDING", (0, 0), (-1, -1), 0),
                ("TOPPADDING", (0, 0), (-1, -1), 0),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 0),
            ]
        )
    )

    # -----------------------------------------------------------------------
    # Complete top header
    # -----------------------------------------------------------------------

    header_table = Table(
        [
            [invoice_title_block],
            [seller_logo_table],
        ],
        colWidths=[content_width],
        hAlign="LEFT",
    )

    header_table.setStyle(
        TableStyle(
            [
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("LEFTPADDING", (0, 0), (-1, -1), 0),
                ("RIGHTPADDING", (0, 0), (-1, -1), 0),
                ("TOPPADDING", (0, 0), (-1, -1), 0),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 0),
                ("BOTTOMPADDING", (0, 0), (0, 0), 3 * mm),
            ]
        )
    )

    # -----------------------------------------------------------------------
    # Customer + invoice metadata
    # -----------------------------------------------------------------------

    customer_content: list[Any] = [
        _paragraph(
            "Bill To:",
            bill_to_title_style,
        )
    ]

    if bill.customer_name:
        customer_content.append(
            _paragraph(
                _clean_text(bill.customer_name),
                customer_name_style,
            )
        )

    if bill.customer_phone:
        customer_content.append(
            _paragraph(
                _clean_text(bill.customer_phone),
                customer_style,
            )
        )

    if bill.customer_address:
        customer_content.append(
            _paragraph(
                _clean_text(bill.customer_address).replace(
                    "\n",
                    "<br/>",
                ),
                customer_style,
            )
        )

    if len(customer_content) == 1:
        customer_content.append(
            _paragraph(
                "Walk-in Customer",
                customer_style,
            )
        )

    invoice_number = _clean_text(bill.invoice_number)

    invoice_info_width = content_width * 0.32

    invoice_info_table = Table(
        [
            [
                _paragraph(
                    "Invoice No:",
                    invoice_meta_label_style,
                ),
                _paragraph(
                    invoice_number,
                    invoice_meta_value_style,
                ),
            ],
            [
                _paragraph(
                    "Invoice Date:",
                    invoice_meta_label_style,
                ),
                _paragraph(
                    _format_date(bill.created_at),
                    invoice_meta_value_style,
                ),
            ],
        ],
        colWidths=[
            invoice_info_width * 0.42,
            invoice_info_width * 0.58,
        ],
        hAlign="RIGHT",
    )

    invoice_info_table.setStyle(
        TableStyle(
            [
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("LEFTPADDING", (0, 0), (-1, -1), 0),
                ("RIGHTPADDING", (0, 0), (-1, -1), 0),
                ("TOPPADDING", (0, 0), (-1, -1), 1),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 2),
            ]
        )
    )

    customer_invoice_table = Table(
        [
            [
                customer_content,
                invoice_info_table,
            ]
        ],
        colWidths=[
            content_width * 0.68,
            content_width * 0.32,
        ],
        hAlign="LEFT",
    )

    customer_invoice_table.setStyle(
        TableStyle(
            [
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("ALIGN", (0, 0), (0, 0), "LEFT"),
                ("ALIGN", (1, 0), (1, 0), "LEFT"),
                ("LEFTPADDING", (0, 0), (-1, -1), 0),
                ("RIGHTPADDING", (0, 0), (-1, -1), 0),
                ("TOPPADDING", (0, 0), (-1, -1), 0),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 0),
            ]
        )
    )

    # -----------------------------------------------------------------------
    # Items table
    # -----------------------------------------------------------------------

    invoice_columns = _get_invoice_columns(bill)

    if not invoice_columns:
        invoice_columns = [
            {
                "key": "item_name",
                "label": "Item",
                "type": "text",
                "source": "core",
                "position": 1,
                "required": True,
            },
            {
                "key": "quantity",
                "label": "Qty",
                "type": "number",
                "source": "core",
                "position": 2,
                "required": True,
            },
            {
                "key": "unit_price",
                "label": "Unit Price",
                "type": "number",
                "source": "core",
                "position": 3,
                "required": True,
            },
            {
                "key": "line_total",
                "label": "Total",
                "type": "number",
                "source": "core",
                "position": 4,
                "required": True,
            },
        ]

    item_rows: list[list[Any]] = []

    header_row: list[Any] = []

    for column in invoice_columns:
        label = _clean_text(
            column.get("label") or column.get("key") or ""
        )

        is_numeric = (
            column.get("key") != "sr_no"
            and (
                column.get("type") == "number"
                or (
                    column.get("source") == "core"
                    and column.get("key")
                    in {
                        "quantity",
                        "unit_price",
                        "line_total",
                    }
                )
            )
        )

        header_row.append(
            _paragraph(
                label.upper(),
                (
                    table_header_center_style
                    if column.get("key") == "sr_no"
                    else table_header_right_style
                    if is_numeric
                    else table_header_style
                ),
            )
        )

    item_rows.append(header_row)

    for item in bill_items:
        row: list[Any] = []

        for column in invoice_columns:
            value = _get_item_column_value(
                item,
                column,
            )

            is_numeric = (
                column.get("key") != "sr_no"
                and (
                    column.get("type") == "number"
                    or (
                        column.get("source") == "core"
                        and column.get("key")
                        in {
                            "quantity",
                            "unit_price",
                            "line_total",
                        }
                    )
                )
            )

            row.append(
                _paragraph(
                    value,
                    (
                        item_center_style
                        if column.get("key") == "sr_no"
                        else item_right_style
                        if is_numeric
                        else item_style
                    ),
                )
            )

        item_rows.append(row)

    if 1 <= len(bill_items) <= 3:
        item_rows.append(
            [
                _paragraph("", item_style)
                for _ in invoice_columns
            ]
        )

    # -----------------------------------------------------------------------
    # Dynamic column widths
    # -----------------------------------------------------------------------

    column_count = len(invoice_columns)

    numeric_columns = [
        index
        for index, column in enumerate(invoice_columns)
        if (
            column.get("type") == "number"
            or (
                column.get("source") == "core"
                and column.get("key")
                in {
                    "quantity",
                    "unit_price",
                    "line_total",
                }
            )
        )
    ]

    column_widths = [0.0] * column_count

    if column_count:
        numeric_width = min(
            22 * mm,
            content_width * 0.16,
        )
        fixed_indices: list[int] = []

        for index, column in enumerate(invoice_columns):
            key = column.get("key")

            if key == "sr_no":
                column_widths[index] = min(12 * mm, content_width * 0.08)
                fixed_indices.append(index)
            elif key == "unit":
                column_widths[index] = min(16 * mm, content_width * 0.10)
                fixed_indices.append(index)
            elif index in numeric_columns:
                column_widths[index] = numeric_width
                fixed_indices.append(index)

        text_indices = [
            index
            for index in range(column_count)
            if index not in fixed_indices
        ]

        fixed_total = sum(column_widths)

        if text_indices:
            # Preserve at least 35% for descriptions and other text columns,
            # even when a custom invoice has many numeric fields.
            fixed_limit = content_width * 0.65
            if fixed_total > fixed_limit:
                scale = fixed_limit / fixed_total
                for index in fixed_indices:
                    column_widths[index] *= scale
                fixed_total = fixed_limit

            remaining_width = max(content_width - fixed_total, 0)
            text_weights = [
                3.0 if invoice_columns[index].get("key") == "item_name" else 1.0
                for index in text_indices
            ]
            total_weight = sum(text_weights)

            for index, weight in zip(text_indices, text_weights):
                column_widths[index] = (
                    remaining_width * weight / total_weight
                )
        elif fixed_total:
            # With only numeric columns, use the available width while
            # retaining narrower serial and unit columns.
            extra_width = max(content_width - fixed_total, 0)
            expandable_indices = [
                index for index in fixed_indices
                if invoice_columns[index].get("key") not in {"sr_no", "unit"}
            ]
            if not expandable_indices:
                expandable_indices = fixed_indices
            share = extra_width / len(expandable_indices)
            for index in expandable_indices:
                column_widths[index] += share

    items_table = Table(
        item_rows,
        colWidths=column_widths,
        repeatRows=1,
        hAlign="LEFT",
    )

    items_table.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#1F2937")),
                ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
                ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),

                (
                    "LEFTPADDING",
                    (0, 0),
                    (-1, -1),
                    3 if density == "dense" else 4 if density == "compact" else 6,
                ),
                (
                    "RIGHTPADDING",
                    (0, 0),
                    (-1, -1),
                    3 if density == "dense" else 4 if density == "compact" else 6,
                ),

                (
                    "TOPPADDING",
                    (0, 0),
                    (-1, 0),
                    table_header_padding,
                ),
                (
                    "BOTTOMPADDING",
                    (0, 0),
                    (-1, 0),
                    table_header_padding,
                ),

                (
                    "TOPPADDING",
                    (0, 1),
                    (-1, -1),
                    table_body_padding,
                ),
                (
                    "BOTTOMPADDING",
                    (0, 1),
                    (-1, -1),
                    table_body_padding,
                ),

                (
                    "LINEBELOW",
                    (0, 1),
                    (-1, -1),
                    0.4,
                    colors.HexColor("#E5E7EB"),
                ),

                (
                    "BOX",
                    (0, 0),
                    (-1, -1),
                    0.5,
                    colors.HexColor("#D1D5DB"),
                ),
            ]
        )
    )

    # Apply saved row highlights. Row 0 is the table header,
    # so invoice items begin at row 1.
    for row_index, item in enumerate(bill_items, start=1):
        if getattr(item, "highlight_style", None) == "yellow":
            items_table.setStyle(
                TableStyle(
                    [
                        (
                            "BACKGROUND",
                            (0, row_index),
                            (-1, row_index),
                            colors.HexColor("#FEF3C7"),
                        ),
                    ]
                )
            )

    # -----------------------------------------------------------------------
    # Totals / amount in words
    # -----------------------------------------------------------------------

    subtotal = _format_money(bill.subtotal)
    discount_amount = _decimal(
        getattr(bill, "discount_amount", Decimal("0.00"))
    ).quantize(Decimal("0.01"))
    shipping_charge = _format_money(bill.shipping_charge)
    total = _format_money(bill.total)
    amount_in_words = _amount_in_words(bill.total)

    totals_rows = [
        [
            "",
            _paragraph(
                "Subtotal",
                total_label_style,
            ),
            _paragraph(
                subtotal,
                subtotal_value_style,
            ),
        ],
    ]

    if discount_amount > 0:
        totals_rows.append(
            [
                "",
                _paragraph(
                    "Discount",
                    total_label_style,
                ),
                _paragraph(
                    f"-{_format_money(discount_amount)}",
                    subtotal_value_style,
                ),
            ]
        )

    totals_rows.extend(
        [
            [
                "",
                _paragraph(
                    "Shipping",
                    total_label_style,
                ),
                _paragraph(
                    shipping_charge,
                    subtotal_value_style,
                ),
            ],
            [
                "",
                _paragraph(
                    "TOTAL",
                    total_label_style,
                ),
                _paragraph(
                    total,
                    total_value_style,
                ),
            ],
        ]
    )

    totals_table = Table(
        totals_rows,
        colWidths=[
            content_width * 0.52,
            content_width * 0.24,
            content_width * 0.24,
        ],
        hAlign="LEFT",
    )

    totals_table.setStyle(
        TableStyle(
            [
                ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                ("ALIGN", (1, 0), (-1, -1), "RIGHT"),
                ("LEFTPADDING", (0, 0), (-1, -1), 5),
                ("RIGHTPADDING", (0, 0), (-1, -1), 5),
                ("TOPPADDING", (0, 0), (-1, -1), 5),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
                (
                    "LINEABOVE",
                    (1, -1),
                    (-1, -1),
                    0.8,
                    colors.HexColor("#1F2937"),
                ),
            ]
        )
    )

    amount_words_table = Table(
        [
            [
                _paragraph(
                    "Amount in Words:",
                    amount_words_label_style,
                ),
                _paragraph(
                    amount_in_words,
                    amount_words_style,
                ),
            ]
        ],
        colWidths=[
            content_width * 0.20,
            content_width * 0.80,
        ],
        hAlign="LEFT",
    )

    amount_words_table.setStyle(
        TableStyle(
            [
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("LEFTPADDING", (0, 0), (-1, -1), 0),
                ("RIGHTPADDING", (0, 0), (-1, -1), 0),
                ("TOPPADDING", (0, 0), (-1, -1), 2),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 2),
            ]
        )
    )

    # -----------------------------------------------------------------------
    # Terms & conditions
    # -----------------------------------------------------------------------

    terms_block = None

    terms_and_conditions = getattr(
        bill,
        "terms_and_conditions",
        None,
    )

    if terms_and_conditions and terms_and_conditions.strip():
        terms_block = Table(
            [
                [
                    _paragraph(
                        "Terms & Conditions",
                        terms_title_style,
                    )
                ],
                [
                    _paragraph(
                        _clean_text(
                            terms_and_conditions
                        ).replace("\n", "<br/>"),
                        terms_style,
                    )
                ],
            ],
            colWidths=[content_width],
            hAlign="LEFT",
        )

        terms_block.setStyle(
            TableStyle(
                [
                    ("VALIGN", (0, 0), (-1, -1), "TOP"),
                    ("LEFTPADDING", (0, 0), (-1, -1), 0),
                    ("RIGHTPADDING", (0, 0), (-1, -1), 0),
                    ("TOPPADDING", (0, 0), (-1, -1), 0),
                    ("BOTTOMPADDING", (0, 0), (-1, -1), 0),
                ]
            )
        )

    # -----------------------------------------------------------------------
    # Authorized signature
    # -----------------------------------------------------------------------
    #
    # The signature section is completely optional.
    #
    # If no authorized signature exists, neither the image nor the
    # "Authorized Signatory" label is rendered and no space is reserved.
    # -----------------------------------------------------------------------

    signature_block = None

    if business_signature:
        signature_content: list[Any] = [
            business_signature,
            Spacer(1, 1.5 * mm),
            _paragraph(
                "Authorized Signatory",
                signatory_style,
            ),
        ]

        signature_block = Table(
            [[signature_content]],
            colWidths=[content_width * 0.32],
            hAlign="RIGHT",
        )

        signature_block.setStyle(
            TableStyle(
                [
                    ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                    ("ALIGN", (0, 0), (-1, -1), "CENTER"),
                    ("LEFTPADDING", (0, 0), (-1, -1), 0),
                    ("RIGHTPADDING", (0, 0), (-1, -1), 0),
                    ("TOPPADDING", (0, 0), (-1, -1), 0),
                    ("BOTTOMPADDING", (0, 0), (-1, -1), 0),
                ]
            )
        )

    # -----------------------------------------------------------------------
    # Footer
    # -----------------------------------------------------------------------

    footer = _paragraph(
        "Thank you for your business.",
        footer_style,
    )

    # -----------------------------------------------------------------------
    # Build story
    # -----------------------------------------------------------------------

    story: list[Any] = [
        header_table,
        Spacer(1, section_gap),
        customer_invoice_table,
        Spacer(1, section_gap),
        items_table,
        Spacer(1, section_gap),
        totals_table,
        Spacer(1, section_gap),
        amount_words_table,
    ]

    if terms_block:
        story.extend(
            [
                Spacer(1, terms_gap),
                terms_block,
            ]
        )

    if signature_block:
        story.extend(
            [
                Spacer(1, signature_gap),
                signature_block,
            ]
        )

    story.extend(
        [
            Spacer(1, section_gap),
            footer,
        ]
    )

    # -----------------------------------------------------------------------
    # Generate PDF
    # -----------------------------------------------------------------------

    document.build(story)

    pdf_bytes = buffer.getvalue()
    buffer.close()

    return pdf_bytes
