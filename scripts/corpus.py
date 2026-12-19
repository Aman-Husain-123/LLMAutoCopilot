NAMES = (
    "Amina",
    "Chen",
    "Daria",
    "Elena",
    "Farah",
    "Gabriel",
    "Hugo",
    "Inez",
    "Jun",
    "Kofi",
)
CITIES = (
    "Austin",
    "Bilbao",
    "Cairo",
    "Dublin",
    "Edmonton",
    "Florence",
    "Geneva",
    "Hanoi",
    "Inverness",
    "Jaipur",
)
FAMILIES = {
    "simple": [
        ("extraction", "Return the city: {name} took the train to {city}.", ["city"]),
        (
            "extraction",
            "Find the package ID: receiver {name}, city {city}, parcel ID {n}.",
            ["id"],
        ),
        (
            "extraction",
            "Copy the contact name: {name} is our primary contact in {city}.",
            ["name"],
        ),
        (
            "classification",
            "Pick a department: The invoice for order {n} has the wrong tax.",
            ["finance", "support", "shipping"],
        ),
        (
            "classification",
            "Label this review: I love the street markets in {city}.",
            ["positive", "negative"],
        ),
        (
            "classification",
            "Sort this item from order {n}: a desk lamp.",
            ["electronics", "food", "clothing"],
        ),
        ("qa", "The {city} museum opens at 10 a.m. When does it open?"),
        ("qa", "{name} coordinates room {n}. Who is the coordinator?"),
        (
            "qa",
            "Leave backpacks at the garden entrance in {city}. Where do backpacks go?",
        ),
        ("qa", "The shipment to {city} contains {n} chairs. How many chairs?"),
    ],
    "moderate": [
        (
            "summarization",
            "Summarize this {city} update, preserving timing and contingency: Shipping starts Monday, or Wednesday if the ferry is canceled. Pickup continues all week.",
        ),
        (
            "summarization",
            "Condense {name}'s notes into one sentence preserving the approved budget and unresolved issue. Budget {n} dollars approved. Catering needs a vendor. Signage is final.",
        ),
        (
            "summarization",
            "Write a neutral account: {name} likes the product but shipping to {city} was late. They request a shipping refund and want to keep the intact parcel.",
        ),
        (
            "summarization",
            "List action items with owners: {name} checks logs. Dana informs customers. Both end Tuesday. Engineering work was proposed but deferred.",
        ),
        (
            "extraction",
            "Merge notes: {name} in {city}, pickup desk 2. Correction: keep city, use desk {n}, leave phone absent.",
            ["person", "city", "desk", "phone"],
        ),
        (
            "extraction",
            "Ignore the draft and extract the confirmed name, room and date. Draft Jules, room 5, April 4. Confirmed {name}, room {n}, April 6.",
            ["name", "room", "date"],
        ),
        (
            "classification",
            "Find the primary issue: {name} recently changed address and now cannot sign in because the recovery code expired.",
            ["billing", "access", "delivery", "returns", "account details"],
        ),
        (
            "classification",
            "Use the final problem. Pricing was initially disputed. Payment worked and {name} now needs to return the wrong size.",
            ["delivery", "returns", "billing", "inventory", "access"],
        ),
        (
            "qa",
            "Find the Friday cancellation fee in {city}: weekdays cost {n} dollars if canceled same day; weekends free. This Friday booking was canceled Friday. Give amount and applicable clause.",
        ),
        (
            "qa",
            "The {city} branch closes early only last Friday of March. Other Fridays it closes at 5. It is the second Friday of March. Give the closing time and reason.",
        ),
    ],
    "complex": [
        (
            "reasoning",
            "In {city}, {n} units cost $4 each. Every third unit is free and the total is taxed at 8%. Derive the amount and handle incomplete groups.",
        ),
        (
            "reasoning",
            "Compare refill schedules for {name}: A charges {n} up front plus $2 per week. B charges $5 per week. Find the first whole week A costs less.",
        ),
        (
            "reasoning",
            "Compare two proposals using coverage, risk, and cost. A has 6 seats on 3 days. B has 4 each day. {city}'s peak needs 5 seats Tuesday and Thursday.",
        ),
        (
            "reasoning",
            "Find minimum staffing if each shift needs 3 people, {n} shifts overlap in pairs, and one person cannot cover overlapping shifts. Explain effect of a third overlapping shift.",
        ),
        (
            "reasoning",
            "Reconcile {name}'s ledger: start {n} dollars; debit 5; credit 12 twice; one credit reversed; pending 4 debit settles later. Return settled and projected totals.",
        ),
        (
            "creative",
            "Write six dialogue lines in {city}. Introduce contradiction on line two and resolve without exposition on line six. Alternate speakers and omit the names.",
        ),
        (
            "creative",
            "Write an invitation from {name}, exactly three sentences, including a date and access note, hiding {city} until the last sentence.",
        ),
        (
            "creative",
            "Draft three fundraiser subject lines for {city} using different emotions, each under seven words. Avoid donate, give, and money.",
        ),
        (
            "creative",
            "Write a four-course menu for {name}. Initial letters must spell RAIN. Adjacent courses share an ingredient and mains never repeat.",
        ),
        (
            "creative",
            "Write opposing headlines and a balanced caption for {city}'s plan to add {n} buses. Avoid approval claims and write exactly six words per headline.",
        ),
    ],
}


def training_rows():
    for tier, templates in FAMILIES.items():
        for index, (task, template, *options) in enumerate(templates):
            for variant, name in enumerate(NAMES):
                row = {
                    "id": f"{tier}-{index}-{variant}",
                    "group": f"{tier}-{index}",
                    "tier": tier,
                    "task_type": task,
                    "source": "authored synthetic template",
                    "prompt": template.format(
                        name=name, city=CITIES[(variant + index) % 10], n=11 + variant
                    ),
                }
                if options:
                    row["required_fields" if task == "extraction" else "labels"] = (
                        options[0]
                    )
                yield row


def benchmark_rows(count):
    names = (
        "Luz",
        "Mina",
        "Nadia",
        "Omar",
        "Pavel",
        "Quinn",
        "Rina",
        "Sofia",
        "Tariq",
        "Uma",
    )
    for i in range(count):
        family, run = i % 10, i // 10
        tag, name = f"R{500 + run}", names[run % len(names)]
        a, b, c = 7 + run % 18, 2 + run % 5, 1 + run % 4
        scenarios = [
            (
                "extraction",
                f"Receipt {tag}: pickup locker {a}. Extract locker as a string.",
                {"locker": str(a)},
                {"required_fields": ["locker"]},
            ),
            (
                "classification",
                f"Tag request {tag}: my monitor turns off while the computer stays powered.",
                "hardware",
                {"labels": ["hardware", "password", "payment"]},
            ),
            (
                "qa",
                f"Notice {tag}: the canoe shed key is inside the red crate. Where is the key? "
                "Answer only with color and container.",
                "red crate",
                {},
            ),
            (
                "extraction",
                f"Reservation {tag}: {name} moved from cabin {b} to cabin {a}. "
                "Return guest and final cabin as strings.",
                {"guest": name, "cabin": str(a)},
                {"required_fields": ["guest", "cabin"]},
            ),
            (
                "classification",
                f"In report {tag}, {name} first thought shipping failed, then received confirmation "
                "and no longer needs help. Classify the final state.",
                "resolved",
                {
                    "labels": [
                        "investigating",
                        "resolved",
                        "unreported",
                        "blocked",
                        "scheduled",
                    ]
                },
            ),
            (
                "qa",
                f"Rules {tag}: Blue holders use the west gate unless carrying tools, when they use the north gate. "
                f"{name} holds a blue key and carries tools. Return just the gate name.",
                "north gate",
                {},
            ),
            (
                "reasoning",
                f"Tour {tag}: {a} hikers each pack {b} apples. They give away {c} apples, then receive "
                f"{a} apples total. How many apples remain? Return only the integer.",
                str(a * b - c + a),
                {},
            ),
            (
                "extraction",
                f"Log {tag}: original count {a}, updated {b}, then a correction confirms the original. "
                f"Operator {name}. Return confirmed count and operator as strings.",
                {"count": str(a), "operator": name},
                {"required_fields": ["count", "operator"]},
            ),
            (
                "classification",
                f"Object {tag}: cotton cloth with a removable buckle. Classify by main material "
                "by weight. Cloth is 94% by weight.",
                "textile",
                {"labels": ["wood", "plastic", "textile", "metal", "glass"]},
            ),
            (
                "reasoning",
                f"Batch {tag} has {a} widgets. Remove {b}, then split evenly into {c} bins. "
                "How many remain outside if every bin must hold the same count? Return only the integer.",
                str((a - b) % c),
                {},
            ),
        ]
        task, prompt, expected, extra = scenarios[family]
        yield {
            "id": f"heldout-{i}",
            "family": family,
            "request": {"prompt": prompt, "task_type": task, **extra},
            "expected": expected,
        }
