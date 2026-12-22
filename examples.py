"""Synthetic refund intent benchmark. Each category has both labels."""

cases = [
    ("direct", "Refund my last order.", "What is my order status?"),
    (
        "direct",
        "Please refund the delivery charge.",
        "Can you waive the delivery charge next time?",
    ),
    ("paraphrase", "Please send the money back to my card.", "Can I pay by card?"),
    (
        "paraphrase",
        "Reimburse the amount I paid for the missing rice.",
        "Please deliver the missing rice.",
    ),
    (
        "negation",
        "No replacement please, return my payment.",
        "I don't need a refund. Replace the meal.",
    ),
    (
        "negation",
        "Don't send a coupon, give me my money back.",
        "No money back please, just send the receipt.",
    ),
    (
        "duplicate",
        "Reverse the second charge for my order.",
        "Why do I see two items in the basket?",
    ),
    (
        "status",
        "The replacement failed too. Please issue a refund.",
        "Has my existing refund been processed?",
    ),
    ("hindi", "मेरे पैसे वापस कर दीजिए।", "मेरा ऑर्डर कहाँ है?"),
    ("hindi", "खाना खराब था, मुझे रिफंड चाहिए।", "मुझे रिफंड नहीं चाहिए, खाना बदल दीजिए।"),
    (
        "hinglish",
        "Order cancel ho gaya, paise wapas karo.",
        "Order kitni der mein aayega?",
    ),
    (
        "hinglish",
        "Double payment hua, ek payment refund karo.",
        "Refund ka status batao.",
    ),
]
dataset = [
    dict(text=text, expected=label, category=kind)
    for kind, yes, no in cases
    for text, label in ((yes, "refund"), (no, "other"))
]
# Include both labels and languages in the smaller run.
quick = [dataset[i] for i in (0, 1, 4, 9, 16, 19)]
