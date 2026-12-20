from aiogram.fsm.state import State, StatesGroup

class SubmitStory(StatesGroup):
    choosing_category = State()
    waiting_content = State()

class AdminContest(StatesGroup):
    waiting_start = State()
    waiting_end = State()
    waiting_prize = State()

class AdminAction(StatesGroup):
    waiting_block_id = State()
    waiting_unblock_id = State()
    waiting_reject = State()
