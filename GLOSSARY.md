# Personal Video Bot

The bot serves one person who searches for films and series and requests videos.

## Language

**Primary User**:
The only person with ongoing access to video search and delivery.
_Avoid_: Subscriber

**Bot Owner**:
The person who receives access alerts and can temporarily enable video search and delivery for testing. The **Bot Owner** is distinct from the **Primary User**.
_Avoid_: Primary User

**Test Mode**:
A time-limited period during which the **Bot Owner** can search for and request videos alongside the **Primary User**. The **Bot Owner** can end it early.
_Avoid_: Administrator mode

**Video Delivery Job**:
The work required to fulfill an accepted request for a video.
_Avoid_: Download

**Queued Job**:
An accepted **Video Delivery Job** waiting for its turn to start.
_Avoid_: Running job

**Running Job**:
A **Video Delivery Job** currently being processed. Only one can run at a time.
_Avoid_: Queued job

**Title**:
A film or a series that can be found by name and added to favorites.
_Avoid_: File

**Episode**:
An individually selectable installment of a series identified by its season and episode number.
_Avoid_: Season

**Release**:
A distribution of a film, episode or collection of episodes offered by a source.
_Avoid_: Title

**Target Video**:
The specific film or episode file selected from a **Release** for delivery.
_Avoid_: Entire release

**Full Russian Dub**:
A Russian-language replacement of the original dialogue, distinct from a voice-over translation.
_Avoid_: Russian audio

**Uncertain Delivery**:
A send whose outcome cannot be established from the available evidence.
_Avoid_: Failed delivery

**Confirmed Delivery**:
A delivery acknowledged by Telegram or explicitly confirmed by the recipient after an **Uncertain Delivery**. It does not establish that the recipient watched the video.
_Avoid_: View

**Delivery History**:
A personal record of confirmed deliveries grouped by **Title**.
_Avoid_: Watch history

**Favorites**:
A personal collection of saved titles, with each series saved as a whole.
_Avoid_: Download queue
