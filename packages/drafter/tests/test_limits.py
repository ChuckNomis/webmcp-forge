from webmcp_forge_drafter.limits import MessageLimit, form_limits, limit_from_message

TEXT = lambda name, label=None: {"name": name, "label": label, "type": "text"}


def test_limit_names_the_field_by_label():
    assert limit_from_message("Name must be at least 3 characters", [TEXT("who", "Name"), TEXT("note")]) \
        == MessageLimit("who", "minLength", 3, "Name must be at least 3 characters")


def test_limit_uses_the_only_text_field_when_none_is_named():
    assert limit_from_message("Please tell us at least 20 characters about your event.",
                              [{"name": "email", "type": "email", "label": "Email"},
                               {"name": "event_details", "type": "textarea", "label": "Event details"}]).field == "event_details"


def test_limit_from_message_is_none_when_two_fields_could_match():
    assert limit_from_message("Must be at least 3 characters", [TEXT("a"), TEXT("b")]) is None


def test_maximum_and_hebrew():
    assert limit_from_message("No more than 200 characters", [TEXT("note")]).keyword == "maxLength"
    assert limit_from_message("נא לכתוב לפחות 10 תווים", [TEXT("note")]).value == 10


def test_no_number_no_limit():
    assert limit_from_message("Please write a longer message", [TEXT("note")]) is None


def test_a_number_without_a_unit_or_too_big_is_not_a_limit():
    assert limit_from_message("Up to 5 guests", [TEXT("note")]) is None
    assert limit_from_message("At least 99999 characters", [TEXT("note")]) is None


def test_field_name_is_read_with_underscores_as_spaces():
    fields = [TEXT("first_name"), TEXT("note")]
    assert limit_from_message("First name: at most 30 characters", fields).field == "first_name"


def test_form_limits_first_message_wins_per_field_and_keyword():
    form = {"fields": [TEXT("note")], "probe_messages": [
        "Write at least 5 characters", "Write at least 9 characters", "No more than 80 characters", "Thanks"]}
    assert [(l.keyword, l.value) for l in form_limits(form)] == [("minLength", 5), ("maxLength", 80)]


def test_n_characters_or_more_is_a_minimum():
    assert limit_from_message("Write 10 characters or more", [TEXT("note")]).keyword == "minLength"


def test_conflicting_repeats_of_one_limit_are_not_a_limit():
    # "at least 3" and "at least 8" in one message: which one is the rule is unclear.
    message = "Note must be at least 3 characters, and at least 8 characters for delivery"
    assert limit_from_message(message, [TEXT("note", "Note")]) is None


def test_the_same_number_repeated_is_that_limit():
    message = "Note: at least 4 characters. Please write at least 4 characters."
    assert limit_from_message(message, [TEXT("note", "Note")]).value == 4


def test_retry_reads_the_refused_value_from_a_nested_body():
    from webmcp_forge_drafter.limits import form_retry
    req = {"method": "POST", "path_template": "/api/w", "status": 422, "request_body_sample": '{"guest": {"phone": "+972"}}'}
    form = {"retry": {"field": "phone", "value": "050", "accepted": True, "request_ids": ["r1"]}, "submit_request_ids": ["r1"]}
    assert form_retry(form, {"r1": req})[0].rejected == "+972"
