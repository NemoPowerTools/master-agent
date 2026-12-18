"""Reading a reply off a chat page that has no markup."""
from masteragent.adapter import extract_reply


def test_reply_after_the_sent_message_without_the_footer():
    before = ["My Chat", "Send", "Answers may be wrong."]
    now = ["My Chat", "what time is it", "It is noon.", "Send", "Answers may be wrong."]
    assert extract_reply("what time is it", before, now) == "It is noon."


def test_a_reply_that_quotes_the_question_is_not_taken_for_it():
    before = ["Chat", "Send"]
    now = ["Chat", "what is six times seven", "You asked: what is six times seven. It is 42.", "Send"]
    assert extract_reply("what is six times seven", before, now) == "You asked: what is six times seven. It is 42."


def test_a_stop_button_below_the_footer_is_left_out():
    before = ["Chat", "Send", "Answers may be wrong."]
    now = ["Chat", "hello", "Hi there", "Send", "Answers may be wrong.", "Stop"]
    assert extract_reply("hello", before, now) == "Hi there"


def test_message_not_on_the_page():
    assert extract_reply("hello", [], ["Chat", "Send"]) is None
