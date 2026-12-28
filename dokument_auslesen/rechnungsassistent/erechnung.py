"""E-Rechnungen (ZUGFeRD/Factur-X und XRechnung, CII und UBL) auslesen."""

from __future__ import annotations

import xml.etree.ElementTree as ET

from . import pruefung


def _name(element) -> str:
    return element.tag.rsplit("}", 1)[-1]


def _finde(wurzel, pfad: str):
    """Sucht 'A/B/C': A irgendwo, B und C jeweils als direkte Kinder."""
    if wurzel is None:
        return None
    erster, *rest = pfad.split("/")
    for start in wurzel.iter():
        if _name(start) != erster:
            continue
        stelle = start
        for teil in rest:
            stelle = next((k for k in stelle if _name(k) == teil), None)
            if stelle is None:
                break
        if stelle is not None:
            return stelle
    return None


def _text(wurzel, *pfade: str) -> str:
    for pfad in pfade:
        element = _finde(wurzel, pfad)
        if element is not None and (element.text or "").strip():
            return pruefung.einzeilig(element.text)
    return ""


def _kind(wurzel, name: str) -> str:
    return next((pruefung.einzeilig(k.text or "") for k in wurzel if _name(k) == name), "")


def _datum(text: str) -> str:
    if len(text) == 8 and text.isdigit():
        return f"{text[:4]}-{text[4:6]}-{text[6:]}"
    return text


def lesen(xml: bytes) -> dict | None:
    """Felder wie bei Ollama, None wenn es keine bekannte E-Rechnung ist."""
    if b"<!DOCTYPE" in xml or b"<!ENTITY" in xml:
        return None
    try:
        w = ET.fromstring(xml)
    except (ET.ParseError, ValueError, LookupError):
        return None
    if _name(w) == "CrossIndustryInvoice":
        felder = {
            "empfaenger_name": _text(w, "PayeeTradeParty/Name", "SellerTradeParty/Name"),
            "iban": _text(w, "PayeePartyCreditorFinancialAccount/IBANID"),
            "bic": _text(w, "PayeeSpecifiedCreditorFinancialInstitution/BICID"),
            "betrag": _text(w, "SpecifiedTradeSettlementHeaderMonetarySummation/DuePayableAmount",
                            "SpecifiedTradeSettlementHeaderMonetarySummation/GrandTotalAmount"),
            "waehrung": _text(w, "InvoiceCurrencyCode"),
            "rechnungsnummer": _text(w, "ExchangedDocument/ID"),
            "kundennummer": _text(w, "BuyerTradeParty/ID"),
            "rechnungsdatum": _datum(_text(w, "ExchangedDocument/IssueDateTime/DateTimeString")),
            "faellig_am": _datum(_text(w, "SpecifiedTradePaymentTerms/DueDateDateTime/DateTimeString")),
        }
    elif _name(w) == "Invoice":
        felder = {
            "empfaenger_name": _text(w, "PayeeParty/PartyName/Name",
                                     "AccountingSupplierParty/Party/PartyLegalEntity/RegistrationName",
                                     "AccountingSupplierParty/Party/PartyName/Name"),
            "iban": _text(w, "PayeeFinancialAccount/ID"),
            "bic": _text(w, "PayeeFinancialAccount/FinancialInstitutionBranch/ID"),
            "betrag": _text(w, "LegalMonetaryTotal/PayableAmount"),
            "waehrung": _kind(w, "DocumentCurrencyCode"),
            "rechnungsnummer": _kind(w, "ID"),
            "kundennummer": _text(w, "AccountingCustomerParty/Party/PartyIdentification/ID"),
            "rechnungsdatum": _kind(w, "IssueDate"),
            "faellig_am": _kind(w, "DueDate"),
        }
    else:
        return None
    felder["iban"] = pruefung.iban_kompakt(felder["iban"])
    felder["betrag"] = pruefung.betrag_mit_punkt(felder["betrag"])
    return felder
