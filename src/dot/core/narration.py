"""Short, deterministic progress cues from validated tool arguments."""

import re
from typing import Any


def _language(request: str) -> int:
    if re.search(r"[\u0b80-\u0bff]", request):
        return 2
    if re.search(
        r"\b(pann\w*|panr\w*|panu\w*|venum|kudu\w*|kaat\w*|soll\w*|thira\w*|podu)\b",
        request,
        re.IGNORECASE,
    ):
        return 1
    return 0


def app_announcement(request: str, app: str, *, done: bool = False) -> str:
    name = {
        "whatsapp": "WhatsApp",
        "notepad": "Notepad",
        "calculator": "Calculator",
    }.get(app.casefold(), app)
    lines = (
        (f"Opened {name}.", f"{name} open pannitten.", f"{name} திறந்துவிட்டேன்.")
        if done
        else (f"I'm opening {name}.", f"{name} open panren.", f"{name} திறக்கிறேன்.")
    )
    return lines[_language(request)]


_PROGRESS = {
    "windows": (
        "Checking the open windows.",
        "Open windows check panren.",
        "திறந்துள்ள சாளரங்களைப் பார்க்கிறேன்.",
    ),
    "window": ("Updating the window.", "Window-a update panren.", "சாளரத்தை மாற்றுகிறேன்."),
    "type_text": ("Typing the text.", "Text type panren.", "உரையைத் தட்டச்சு செய்கிறேன்."),
    "click_editor": (
        "Clicking in the editor.",
        "Editor-la click panren.",
        "எடிட்டரில் கிளிக் செய்கிறேன்.",
    ),
    "list_files": (
        "Listing the files.",
        "Files list panren.",
        "கோப்புகளைப் பட்டியலிடுகிறேன்.",
    ),
    "open_folder": (
        "Opening the folder.",
        "Folder open panren.",
        "கோப்புறையைத் திறக்கிறேன்.",
    ),
    "create_folder": (
        "Creating the folder.",
        "Folder create panren.",
        "கோப்புறையை உருவாக்குகிறேன்.",
    ),
    "open_file": ("Opening the file.", "File open panren.", "கோப்பைத் திறக்கிறேன்."),
    "read_file": ("Reading the file.", "File read panren.", "கோப்பைப் படிக்கிறேன்."),
    "create_file": ("Creating the file.", "File create panren.", "கோப்பை உருவாக்குகிறேன்."),
    "move_file": ("Moving the file.", "File move panren.", "கோப்பை நகர்த்துகிறேன்."),
    "copy_file": ("Copying the file.", "File copy panren.", "கோப்பை நகலெடுக்கிறேன்."),
    "delete_file": (
        "Moving the file to the Recycle Bin.",
        "File-a Recycle Bin-ku anuppuren.",
        "கோப்பை மறுசுழற்சித் தொட்டிக்கு நகர்த்துகிறேன்.",
    ),
    "shell": ("Running the command.", "Command run panren.", "கட்டளையை இயக்குகிறேன்."),
    "app_control": (
        "Updating the DOT window.",
        "DOT window-a update panren.",
        "DOT சாளரத்தை மாற்றுகிறேன்.",
    ),
    "system_info": (
        "Checking system information.",
        "System info check panren.",
        "கணினி விவரங்களைப் பார்க்கிறேன்.",
    ),
    "volume": ("Adjusting the volume.", "Volume adjust panren.", "ஒலியளவை மாற்றுகிறேன்."),
    "screenshot": (
        "Taking the screenshot.",
        "Screenshot edukkuren.",
        "திரைப்பிடிப்பு எடுக்கிறேன்.",
    ),
    "clipboard_read": (
        "Reading the clipboard.",
        "Clipboard read panren.",
        "கிளிப்போர்டைப் படிக்கிறேன்.",
    ),
    "clipboard_write": (
        "Updating the clipboard.",
        "Clipboard update panren.",
        "கிளிப்போர்டை மாற்றுகிறேன்.",
    ),
    "open_url": ("Opening the link.", "Link open panren.", "இணைப்பைத் திறக்கிறேன்."),
    "web_search": ("Searching the web.", "Web-la theduren.", "இணையத்தில் தேடுகிறேன்."),
    "fetch_page": (
        "Reading the web page.",
        "Web page read panren.",
        "இணையப் பக்கத்தைப் படிக்கிறேன்.",
    ),
    "note": ("Saving the note.", "Note save panren.", "குறிப்பைச் சேமிக்கிறேன்."),
    "notes": ("Looking up your notes.", "Notes edukkuren.", "குறிப்புகளைப் பார்க்கிறேன்."),
    "remind": (
        "Setting the reminder.",
        "Reminder set panren.",
        "நினைவூட்டலை அமைக்கிறேன்.",
    ),
    "remember": (
        "Saving to long-term memory.",
        "Long-term memory-la save panren.",
        "நீண்டகால நினைவில் சேமிக்கிறேன்.",
    ),
    "recall": (
        "Searching long-term memory.",
        "Memory-la thedi paakuren.",
        "நினைவகத்தில் தேடுகிறேன்.",
    ),
    "forget": (
        "Removing that memory.",
        "Antha memory-a delete panren.",
        "அந்த நினைவை நீக்குகிறேன்.",
    ),
    "save_instruction": (
        "Saving your instruction.",
        "Instruction memory-la save panren.",
        "வழிமுறை நினைவில் சேமிக்கிறேன்.",
    ),
    "record_lesson": (
        "Recording the self-improvement lesson.",
        "Self-improvement lesson save panren.",
        "சுய-மேம்பாட்டுப் பாடத்தைச் சேமிக்கிறேன்.",
    ),
    "list_skills": (
        "Listing available skills.",
        "Skills list paakuren.",
        "திறன்களைப் பட்டியலிடுகிறேன்.",
    ),
    "read_skill": (
        "Reading the skill instructions.",
        "Skill instructions padikkuren.",
        "திறன் வழிமுறைகளைப் படிக்கிறேன்.",
    ),
    "save_skill": (
        "Saving the skill to the skills folder.",
        "Skill folder-la save panren.",
        "திறனை கோப்புறையில் சேமிக்கிறேன்.",
    ),
    "screen_look": (
        "Inspecting the screen.",
        "Screen-a paakuren.",
        "திரையைப் பார்க்கிறேன்.",
    ),
    "mouse_control": (
        "Using the mouse cursor.",
        "Mouse cursor-a use panren.",
        "மவுஸ் கர்சரை இயக்குகிறேன்.",
    ),
    "mouse_drag": (
        "Dragging with the mouse.",
        "Mouse drag panren.",
        "மவுஸ் மூலம் இழுக்கிறேன்.",
    ),
    "keyboard_control": (
        "Sending keyboard input.",
        "Keyboard type panren.",
        "விசைப்பலகை உள்ளீட்டை அனுப்புகிறேன்.",
    ),
    "read_emails": (
        "Checking your Gmail messages.",
        "Gmail messages check panren.",
        "உங்கள் ஜிமெயில் செய்திகளைப் பார்க்கிறேன்.",
    ),
    "send_email": (
        "Sending the email.",
        "Email anuppuren.",
        "மின்னஞ்சல் அனுப்புகிறேன்.",
    ),
    "reply_email": (
        "Replying to the email.",
        "Email-ku reply panren.",
        "மின்னஞ்சலுக்குப் பதிலளிக்கிறேன்.",
    ),
}


def progress_line(request: str, name: str, args: dict[str, Any]) -> str:
    if name == "open_app":
        return app_announcement(request, args["app"])
    return _PROGRESS[name][_language(request)]


def task_completed(request: str) -> str:
    return ("Completed.", "Mudichitten.", "முடித்துவிட்டேன்.")[_language(request)]
