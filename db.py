import time
import sqlite3
from typing import Optional, Dict, Any
from config import DB_PATH, CHANNEL_USERNAME


def get_db() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH, timeout=30.0, check_same_thread=False, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA synchronous=NORMAL;")
    conn.execute("PRAGMA busy_timeout=30000;")
    conn.execute("PRAGMA cache_size=-64000;")
    conn.execute("PRAGMA temp_store=MEMORY;")
    conn.execute("PRAGMA foreign_keys=ON;")
    return conn


def init_db() -> None:
    conn = get_db()
    try:
        conn.execute("BEGIN IMMEDIATE")
        cur = conn.cursor()
        cur.execute("""
        CREATE TABLE IF NOT EXISTS users (
            tg_id INTEGER PRIMARY KEY,
            username TEXT DEFAULT '',
            first_name TEXT DEFAULT 'Player',
            photo_url TEXT DEFAULT '',
            balance REAL DEFAULT 0.0,
            tickets INTEGER DEFAULT 0,
            best_mult REAL DEFAULT 0.0,
            best_win REAL DEFAULT 0.0,
            contest_wins INTEGER DEFAULT 0,
            referred_by INTEGER DEFAULT NULL,
            ref_count INTEGER DEFAULT 0,
            ref_dep_rewards INTEGER DEFAULT 0,
            ref_earned_ton REAL DEFAULT 0.0,
            last_daily_ts INTEGER DEFAULT 0,
            is_banned INTEGER DEFAULT 0,
            created_at INTEGER DEFAULT 0
        );
        """)

        cur.execute("""
        CREATE TABLE IF NOT EXISTS deposits (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            tg_id INTEGER,
            method TEXT,
            base_amount REAL,
            exact_amount REAL,
            wallet_address TEXT,
            status TEXT DEFAULT 'pending',
            tries INTEGER DEFAULT 0,
            tx_hash TEXT DEFAULT '',
            created_at INTEGER
        );
        """)

        cur.execute("""
        CREATE TABLE IF NOT EXISTS contests (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            code TEXT,
            title TEXT,
            description TEXT,
            prize_ton REAL,
            winners_count INTEGER DEFAULT 3,
            end_ts INTEGER,
            status TEXT DEFAULT 'active',
            entries_json TEXT DEFAULT '{}',
            winners_json TEXT DEFAULT '[]',
            created_at INTEGER
        );
        """)

        cur.execute("""
        CREATE TABLE IF NOT EXISTS tasks (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            task_key TEXT UNIQUE,
            title TEXT,
            description TEXT,
            reward_type TEXT DEFAULT 'ticket',
            reward_amount REAL DEFAULT 1,
            target_count INTEGER DEFAULT 1,
            channel_username TEXT DEFAULT '',
            expires_ts INTEGER DEFAULT 0,
            active INTEGER DEFAULT 1
        );
        """)

        cur.execute("""
        CREATE TABLE IF NOT EXISTS promos (
            code TEXT PRIMARY KEY,
            reward_type TEXT DEFAULT 'ton',
            amount REAL DEFAULT 1.0,
            max_uses INTEGER DEFAULT 100,
            used_count INTEGER DEFAULT 0,
            expires_ts INTEGER DEFAULT 0,
            claimed_by_json TEXT DEFAULT '[]'
        );
        """)

        cur.execute("""
        CREATE TABLE IF NOT EXISTS nft_catalog (
            id TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            price_ton REAL NOT NULL,
            rarity TEXT DEFAULT 'rare',
            icon TEXT DEFAULT '',
            lottie_url TEXT DEFAULT ''
        );
        """)

        cur.execute("""
        CREATE TABLE IF NOT EXISTS user_nfts (
            uid TEXT PRIMARY KEY,
            tg_id INTEGER NOT NULL,
            nft_id TEXT NOT NULL,
            name TEXT NOT NULL,
            price_ton REAL NOT NULL,
            rarity TEXT DEFAULT 'rare',
            icon TEXT DEFAULT '',
            lottie_url TEXT DEFAULT '',
            status TEXT DEFAULT 'owned',
            created_at INTEGER DEFAULT 0
        );
        """)

        cur.execute("""
        CREATE TABLE IF NOT EXISTS nft_requests (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            req_type TEXT NOT NULL,
            tg_id INTEGER NOT NULL,
            username TEXT DEFAULT '',
            nft_uid TEXT DEFAULT '',
            nft_id TEXT NOT NULL,
            nft_name TEXT NOT NULL,
            icon TEXT DEFAULT '',
            price_ton REAL DEFAULT 0.0,
            status TEXT DEFAULT 'pending',
            created_at INTEGER DEFAULT 0
        );
        """)

        cur.execute("""
        CREATE TABLE IF NOT EXISTS live_feed (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            game TEXT NOT NULL,
            tg_id INTEGER DEFAULT 0,
            player_name TEXT DEFAULT 'Player',
            photo_url TEXT DEFAULT '',
            amount_ton REAL DEFAULT 0.0,
            detail TEXT DEFAULT '',
            created_at INTEGER DEFAULT 0
        );
        """)
        cur.execute("CREATE INDEX IF NOT EXISTS idx_live_feed_id ON live_feed(id DESC);")

        cur.execute("""
        CREATE TABLE IF NOT EXISTS bot_kv (
            k TEXT PRIMARY KEY,
            v TEXT NOT NULL
        );
        """)

        cur.execute("""
        CREATE TABLE IF NOT EXISTS global_sequences (
            game_key TEXT PRIMARY KEY,
            seq INTEGER NOT NULL DEFAULT 1
        );
        """)
        cur.execute("""
        CREATE TABLE IF NOT EXISTS game_histories (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            game_key TEXT NOT NULL,
            tg_id INTEGER NOT NULL DEFAULT 0,
            round_code TEXT NOT NULL DEFAULT '#0001',
            payload_json TEXT NOT NULL,
            created_at INTEGER NOT NULL
        );
        """)
        cur.execute("""
        CREATE TABLE IF NOT EXISTS pvp_live_state (
            id INTEGER PRIMARY KEY CHECK (id = 1),
            state_json TEXT NOT NULL,
            updated_at INTEGER NOT NULL
        );
        """)
        cur.execute("CREATE INDEX IF NOT EXISTS idx_game_histories_key_user ON game_histories(game_key, tg_id, id DESC);")


        cur.execute("CREATE INDEX IF NOT EXISTS idx_users_balance ON users(balance DESC);")
        cur.execute("CREATE INDEX IF NOT EXISTS idx_deposits_tg_status ON deposits(tg_id, status);")
        cur.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_deposits_tx_hash ON deposits(tx_hash) WHERE tx_hash != '';")
        cur.execute("CREATE INDEX IF NOT EXISTS idx_user_nfts_tg_status ON user_nfts(tg_id, status);")
        cur.execute("CREATE INDEX IF NOT EXISTS idx_nft_req_status ON nft_requests(status, created_at DESC);")
        cur.execute("CREATE INDEX IF NOT EXISTS idx_contests_status ON contests(status);")

        default_tasks = [
            ("sub_channel", f"Kanalga obuna ({CHANNEL_USERNAME})", f"Rasmiy {CHANNEL_USERNAME} kanaliga obuna bo'ling va tekshiring", "ticket", 15, 1, CHANNEL_USERNAME, 0, 1),
            ("daily_ticket", "Kunlik Bilet (Har 24 soatda)", "Har 24 soatda kiring va 1 ta bepul bilet oling", "ticket", 1, 1, "", 0, 1),
            ("ref_friends", "Do'st taklif qilish (0/5)", "Har bir taklif qilingan do'st uchun +2 bilet (5 tagacha)", "ticket", 2, 5, "", 0, 1),
            ("crash_2x", "Raketka 2.00x+ ustasi (0/5)", "Raketka o'yinida 5 marta 2.00x yoki yuqorida yechib oling", "ticket", 50, 5, "", 0, 1),
            ("roulette_zero", "Ruletka Yashil Zero 14x (0/3)", "Ruletkada Yashil Zero (#0) tushiring (har biriga +50 bilet)", "ticket", 50, 3, "", 0, 1),
        ]
        for t in default_tasks:
            cur.execute("""
            INSERT OR IGNORE INTO tasks (task_key, title, description, reward_type, reward_amount, target_count, channel_username, expires_ts, active)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, t)

        default_nfts = [
            ('plush_pepe', 'Plush Pepe', 6949.8, 'mythic', '🐸', 'https://nft.fragment.com/gift/plushpepe-1.lottie.json'),
            ('heart_locket', 'Heart Locket', 1570.0, 'mythic', '💖', 'https://nft.fragment.com/gift/heartlocket-1.lottie.json'),
            ('resistance_dog', 'Resistance Dog', 520.0, 'mythic', '🐶', 'https://nft.fragment.com/gift/resistancedog-7137.lottie.json'),
            ('durovs_cap', "Durov's Cap", 421.98, 'mythic', '🧢', 'https://nft.fragment.com/gift/durovscap-1.lottie.json'),
            ('scared_cat', 'Scared Cat', 288.66, 'mythic', '🙀', 'https://nft.fragment.com/gift/scaredcat-1.lottie.json'),
            ('precious_peach', 'Precious Peach', 285.0, 'mythic', '🍑', 'https://nft.fragment.com/gift/preciouspeach-1.lottie.json'),
            ('heroic_helmet', 'Heroic Helmet', 195.52, 'legendary', '🪖', 'https://nft.fragment.com/gift/heroichelmet-1.lottie.json'),
            ('durovs_glasses', "Durov's Glasses", 148.22, 'legendary', '🕶️', 'https://nft.fragment.com/gift/durovsglasses-2.lottie.json'),
            ('loot_bag', 'Loot Bag', 147.16, 'legendary', '💰', 'https://nft.fragment.com/gift/lootbag-1.lottie.json'),
            ('nail_bracelet', 'Nail Bracelet', 144.83, 'legendary', '💍', 'https://nft.fragment.com/gift/nailbracelet-1.lottie.json'),
            ('astral_shard', 'Astral Shard', 143.33, 'legendary', '🔮', 'https://nft.fragment.com/gift/astralshard-1.lottie.json'),
            ('westside_sign', 'Westside Sign', 137.66, 'legendary', '🤟', 'https://nft.fragment.com/gift/westsidesign-1.lottie.json'),
            ('mighty_arm', 'Mighty Arm', 132.6, 'legendary', '💪', 'https://nft.fragment.com/gift/mightyarm-1.lottie.json'),
            ('perfume_bottle', 'Perfume Bottle', 91.68, 'epic', '🧴', 'https://nft.fragment.com/gift/perfumebottle-1.lottie.json'),
            ('low_rider', 'Low Rider', 89.18, 'epic', '🚗', 'https://nft.fragment.com/gift/lowrider-1.lottie.json'),
            ('ion_gem', 'Ion Gem', 86.18, 'epic', '💎', 'https://nft.fragment.com/gift/iongem-1.lottie.json'),
            ('artisan_brick', 'Artisan Brick', 82.24, 'epic', '🧱', 'https://nft.fragment.com/gift/artisanbrick-1.lottie.json'),
            ('gem_signet', 'Gem Signet', 74.84, 'epic', '💍', 'https://nft.fragment.com/gift/gemsignet-1.lottie.json'),
            ('mini_oscar', 'Mini Oscar', 74.46, 'epic', '🏆', 'https://nft.fragment.com/gift/minioscar-1.lottie.json'),
            ('magic_potion', 'Magic Potion', 69.48, 'epic', '🧪', 'https://nft.fragment.com/gift/magicpotion-1.lottie.json'),
            ('swiss_watch', 'Swiss Watch', 68.78, 'epic', '⌚', 'https://nft.fragment.com/gift/swisswatch-1.lottie.json'),
            ('kissed_frog', 'Kissed Frog', 55.86, 'epic', '🐸', 'https://nft.fragment.com/gift/kissedfrog-1.lottie.json'),
            ('sharp_tongue', 'Sharp Tongue', 52.92, 'epic', '👅', 'https://nft.fragment.com/gift/sharptongue-1.lottie.json'),
            ('bonded_ring', 'Bonded Ring', 51.99, 'epic', '💍', 'https://nft.fragment.com/gift/bondedring-1.lottie.json'),
            ('vintage_cigar', 'Vintage Cigar', 46.5, 'epic', '🚬', 'https://nft.fragment.com/gift/vintagecigar-1.lottie.json'),
            ('voodoo_doll', 'Voodoo Doll', 45.5, 'epic', '🪆', 'https://nft.fragment.com/gift/voodoodoll-1.lottie.json'),
            ('neko_helmet', 'Neko Helmet', 44.15, 'epic', '🐱', 'https://nft.fragment.com/gift/nekohelmet-1.lottie.json'),
            ('diamond_ring', 'Diamond Ring', 42.36, 'epic', '💎', 'https://nft.fragment.com/gift/diamondring-1.lottie.json'),
            ('toy_bear', 'Toy Bear', 40.91, 'epic', '🧸', 'https://nft.fragment.com/gift/toybear-1.lottie.json'),
            ('signet_ring', 'Signet Ring', 39.78, 'rare', '💍', 'https://nft.fragment.com/gift/signetring-1.lottie.json'),
            ('genie_lamp', 'Genie Lamp', 38.45, 'rare', '🪔', 'https://nft.fragment.com/gift/genielamp-1.lottie.json'),
            ('eternal_rose', 'Eternal Rose', 33.23, 'rare', '🌹', 'https://nft.fragment.com/gift/eternalrose-1.lottie.json'),
            ('electric_skull', 'Electric Skull', 32.34, 'rare', '💀', 'https://nft.fragment.com/gift/electricskull-1.lottie.json'),
            ('rare_bird', 'Rare Bird', 31.55, 'rare', '🕊️', 'https://nft.fragment.com/gift/rarebird-1.lottie.json'),
            ('khabibs_papakha', "Khabib's Papakha", 31.5, 'rare', '🐑', 'https://nft.fragment.com/gift/khabibspapakha-1.lottie.json'),
            ('bling_binky', 'Bling Binky', 29.98, 'rare', '🍼', 'https://nft.fragment.com/gift/blingbinky-1.lottie.json'),
            ('cupid_charm', 'Cupid Charm', 25.5, 'rare', '💘', 'https://nft.fragment.com/gift/cupidcharm-1.lottie.json'),
            ('sky_stilettos', 'Sky Stilettos', 24.0, 'rare', '👠', 'https://nft.fragment.com/gift/skystilettos-1.lottie.json'),
            ('trapped_heart', 'Trapped Heart', 20.0, 'rare', '❤️', 'https://nft.fragment.com/gift/trappedheart-1.lottie.json'),
            ('ufc_strike', 'UFC Strike', 19.99, 'rare', '🥊', 'https://nft.fragment.com/gift/ufcstrike-1.lottie.json'),
            ('ionic_dryer', 'Ionic Dryer', 18.4, 'rare', '💨', 'https://nft.fragment.com/gift/ionicdryer-1.lottie.json'),
            ('love_potion', 'Love Potion', 18.1, 'rare', '🧪', 'https://nft.fragment.com/gift/lovepotion-1.lottie.json'),
            ('snoop_cigar', 'Snoop Cigar', 17.98, 'rare', '🚬', 'https://nft.fragment.com/gift/snoopcigar-85491.lottie.json'),
            ('lucky_locket', 'Lucky Locket', 14.99, 'rare', '🍀', 'https://nft.fragment.com/gift/luckylocket-1.lottie.json'),
            ('valentine_box', 'Valentine Box', 14.75, 'rare', '💝', 'https://nft.fragment.com/gift/valentinebox-1.lottie.json'),
            ('crystal_ball', 'Crystal Ball', 14.69, 'rare', '🔮', 'https://nft.fragment.com/gift/crystalball-1.lottie.json'),
            ('record_player', 'Record Player', 14.48, 'rare', '📻', 'https://nft.fragment.com/gift/recordplayer-1.lottie.json'),
            ('flying_broom', 'Flying Broom', 13.7, 'rare', '🧹', 'https://nft.fragment.com/gift/flyingbroom-1.lottie.json'),
            ('skull_flower', 'Skull Flower', 13.5, 'rare', '🌺', 'https://nft.fragment.com/gift/skullflower-1.lottie.json'),
            ('mad_pumpkin', 'Mad Pumpkin', 13.15, 'rare', '🎃', 'https://nft.fragment.com/gift/madpumpkin-1.lottie.json'),
            ('sakura_flower', 'Sakura Flower', 12.39, 'rare', '🌸', 'https://nft.fragment.com/gift/sakuraflower-1.lottie.json'),
            ('hanging_star', 'Hanging Star', 10.95, 'rare', '⭐', 'https://nft.fragment.com/gift/hangingstar-1.lottie.json'),
            ('jingle_bells', 'Jingle Bells', 10.88, 'rare', '🔔', 'https://nft.fragment.com/gift/jinglebells-1.lottie.json'),
            ('top_hat', 'Top Hat', 10.87, 'rare', '🎩', 'https://nft.fragment.com/gift/tophat-1.lottie.json'),
            ('jelly_bunny', 'Jelly Bunny', 10.5, 'rare', '🐰', 'https://nft.fragment.com/gift/jellybunny-1.lottie.json'),
            ('berry_box', 'Berry Box', 10.23, 'rare', '🍓', 'https://nft.fragment.com/gift/berrybox-1.lottie.json'),
            ('bunny_muffin', 'Bunny Muffin', 9.99, 'common', '🧁', 'https://nft.fragment.com/gift/bunnymuffin-1.lottie.json'),
            ('sleigh_bell', 'Sleigh Bell', 9.99, 'common', '🔔', 'https://nft.fragment.com/gift/sleighbell-1.lottie.json'),
            ('snow_mittens', 'Snow Mittens', 9.65, 'common', '🧤', 'https://nft.fragment.com/gift/snowmittens-1.lottie.json'),
            ('joyful_bundle', 'Joyful Bundle', 9.49, 'common', '🎁', 'https://nft.fragment.com/gift/joyfulbundle-1.lottie.json'),
            ('evil_eye', 'Evil Eye', 9.45, 'common', '🧿', 'https://nft.fragment.com/gift/evileye-1.lottie.json'),
            ('jolly_chimp', 'Jolly Chimp', 9.2, 'common', '🐵', 'https://nft.fragment.com/gift/jollychimp-1.lottie.json'),
            ('myth_mask', 'Myth Mask', 9.0, 'common', '🎭', 'https://nft.fragment.com/gift/mythmask-2.lottie.json'),
            ('fine_pen', 'Fine Pen', 8.9, 'common', '🖋️', 'https://nft.fragment.com/gift/finepen-1.lottie.json'),
            ('santa_hat', 'Santa Hat', 8.8, 'common', '🎅', 'https://nft.fragment.com/gift/santahat-1.lottie.json'),
            ('snow_globe', 'Snow Globe', 8.63, 'common', '❄️', 'https://nft.fragment.com/gift/snowglobe-1.lottie.json'),
            ('surge_board', 'Surge Board', 7.76, 'common', '🏄', 'https://nft.fragment.com/gift/surgeboard-1.lottie.json'),
            ('spy_agaric', 'Spy Agaric', 7.65, 'common', '🍄', 'https://nft.fragment.com/gift/spyagaric-1.lottie.json'),
            ('input_key', 'Input Key', 7.45, 'common', '⌨️', 'https://nft.fragment.com/gift/inputkey-1.lottie.json'),
            ('light_sword', 'Light Sword', 7.4, 'common', '⚔️', 'https://nft.fragment.com/gift/lightsword-1.lottie.json'),
            ('eternal_candle', 'Eternal Candle', 6.9, 'common', '🕯️', 'https://nft.fragment.com/gift/eternalcandle-1.lottie.json'),
            ('snoop_dogg', 'Snoop Dogg', 6.72, 'common', '🐕', 'https://nft.fragment.com/gift/snoopdogg-49676.lottie.json'),
            ('liberty_figure', 'Liberty Figure', 6.7, 'common', '🗽', 'https://nft.fragment.com/gift/libertyfigure-1.lottie.json'),
            ('moon_pendant', 'Moon Pendant', 6.68, 'common', '🌙', 'https://nft.fragment.com/gift/moonpendant-1.lottie.json'),
            ('swag_bag', 'Swag Bag', 6.68, 'common', '🛍️', 'https://nft.fragment.com/gift/swagbag-1.lottie.json'),
            ('lush_bouquet', 'Lush Bouquet', 6.59, 'common', '💐', 'https://nft.fragment.com/gift/lushbouquet-1.lottie.json'),
            ('spring_basket', 'Spring Basket', 6.5, 'common', '🧺', 'https://nft.fragment.com/gift/springbasket-1.lottie.json'),
            ('desk_calendar', 'Desk Calendar', 6.4, 'common', '📅', 'https://nft.fragment.com/gift/deskcalendar-1.lottie.json'),
            ('witch_hat', 'Witch Hat', 6.4, 'common', '🧙', 'https://nft.fragment.com/gift/witchhat-1.lottie.json'),
            ('bow_tie', 'Bow Tie', 6.3, 'common', '🎀', 'https://nft.fragment.com/gift/bowtie-1.lottie.json'),
            ('cookie_heart', 'Cookie Heart', 6.29, 'common', '🍪', 'https://nft.fragment.com/gift/cookieheart-1.lottie.json'),
            ('restless_jar', 'Restless Jar', 6.28, 'common', '🫙', 'https://nft.fragment.com/gift/restlessjar-1.lottie.json'),
            ('homemade_cake', 'Homemade Cake', 6.12, 'common', '🎂', 'https://nft.fragment.com/gift/homemadecake-1.lottie.json'),
            ('clover_pin', 'Clover Pin', 5.98, 'common', '🍀', 'https://nft.fragment.com/gift/cloverpin-1.lottie.json'),
            ('mousse_cake', 'Mousse Cake', 5.89, 'common', '🍰', 'https://nft.fragment.com/gift/moussecake-1.lottie.json'),
            ('winter_wreath', 'Winter Wreath', 5.88, 'common', '🎄', 'https://nft.fragment.com/gift/winterwreath-1.lottie.json'),
            ('bday_candle', 'B-Day Candle', 5.79, 'common', '🕯️', 'https://nft.fragment.com/gift/bdaycandle-1.lottie.json'),
            ('party_sparkler', 'Party Sparkler', 5.79, 'common', '🎇', 'https://nft.fragment.com/gift/partysparkler-1.lottie.json'),
            ('stellar_rocket', 'Stellar Rocket', 5.78, 'common', '🚀', 'https://nft.fragment.com/gift/stellarrocket-1.lottie.json'),
            ('hex_pot', 'Hex Pot', 5.74, 'common', '🧪', 'https://nft.fragment.com/gift/hexpot-10348.lottie.json'),
            ('pretty_posy', 'Pretty Posy', 5.69, 'common', '💐', 'https://nft.fragment.com/gift/prettyposy-1.lottie.json'),
            ('money_pot', 'Money Pot', 5.65, 'common', '🍯', 'https://nft.fragment.com/gift/moneypot-1.lottie.json'),
            ('ginger_cookie', 'Ginger Cookie', 5.6, 'common', '🍪', 'https://nft.fragment.com/gift/gingercookie-1.lottie.json'),
            ('spiced_wine', 'Spiced Wine', 5.59, 'common', '🍷', 'https://nft.fragment.com/gift/spicedwine-1.lottie.json'),
            ('timeless_book', 'Timeless Book', 5.58, 'common', '📖', 'https://nft.fragment.com/gift/timelessbook-1.lottie.json'),
            ('star_notepad', 'Star Notepad', 5.48, 'common', '📓', 'https://nft.fragment.com/gift/starnotepad-1.lottie.json'),
            ('mood_pack', 'Mood Pack', 5.33, 'common', '🎒', 'https://nft.fragment.com/gift/moodpack-1.lottie.json'),
            ('jack_in_the_box', 'Jack-in-the-Box', 5.29, 'common', '🎁', 'https://nft.fragment.com/gift/jackinthebox-1.lottie.json'),
            ('happy_brownie', 'Happy Brownie', 5.29, 'common', '💩', 'https://nft.fragment.com/gift/happybrownie-1.lottie.json'),
            ('holiday_drink', 'Holiday Drink', 5.25, 'common', '☕', 'https://nft.fragment.com/gift/holidaydrink-1.lottie.json'),
            ('tama_gadget', 'Tama Gadget', 5.24, 'common', '📟', 'https://nft.fragment.com/gift/tamagadget-1.lottie.json'),
            ('victory_medal', 'Victory Medal', 5.2, 'common', '🏅', 'https://nft.fragment.com/gift/victorymedal-1.lottie.json'),
            ('fresh_socks', 'Fresh Socks', 5.19, 'common', '🧦', 'https://nft.fragment.com/gift/freshsocks-1.lottie.json'),
            ('hypno_lollipop', 'Hypno Lollipop', 5.16, 'common', '🍭', 'https://nft.fragment.com/gift/hypnolollipop-1.lottie.json'),
            ('jester_hat', 'Jester Hat', 5.0, 'common', '🃏', 'https://nft.fragment.com/gift/jesterhat-1.lottie.json'),
            ('easter_egg', 'Easter Egg', 4.99, 'common', '🥚', 'https://nft.fragment.com/gift/easteregg-1.lottie.json'),
            ('pet_snake', 'Pet Snake', 4.99, 'common', '🐍', 'https://nft.fragment.com/gift/petsnake-1.lottie.json'),
            ('mirage_lamp', 'Mirage Lamp', 4.98, 'common', '🏮', 'https://nft.fragment.com/gift/miragelamp-17129.lottie.json'),
            ('snake_box', 'Snake Box', 4.9, 'common', '📦', 'https://nft.fragment.com/gift/snakebox-1.lottie.json'),
            ('candy_cane', 'Candy Cane', 4.89, 'common', '🍬', 'https://nft.fragment.com/gift/candycane-1.lottie.json'),
            ('ice_cream', 'Ice Cream', 4.89, 'common', '🍦', 'https://nft.fragment.com/gift/icecream-1.lottie.json'),
            ('lol_pop', 'Lol Pop', 4.89, 'common', '🍭', 'https://nft.fragment.com/gift/lolpop-1.lottie.json'),
            ('big_year', 'Big Year', 4.88, 'common', '🎉', 'https://nft.fragment.com/gift/bigyear-1.lottie.json'),
            ('vice_cream', 'Vice Cream', 4.84, 'common', '🍨', 'https://nft.fragment.com/gift/vicecream-4.lottie.json'),
            ('instant_ramen', 'Instant Ramen', 4.8, 'common', '🍜', 'https://nft.fragment.com/gift/instantramen-1.lottie.json'),
            ('pool_float', 'Pool Float', 4.8, 'common', '🦩', 'https://nft.fragment.com/gift/poolfloat-1.lottie.json'),
            ('whip_cupcake', 'Whip Cupcake', 4.8, 'common', '🧁', 'https://nft.fragment.com/gift/whipcupcake-1.lottie.json'),
            ('xmas_stocking', 'Xmas Stocking', 4.8, 'common', '🧦', 'https://nft.fragment.com/gift/xmasstocking-1.lottie.json'),
            ('lunar_snake', 'Lunar Snake', 4.78, 'common', '🐍', 'https://nft.fragment.com/gift/lunarsnake-1.lottie.json'),
            ('chill_flame', 'Chill Flame', 3.88, 'common', '🔥', 'https://nft.fragment.com/gift/chillflame-1.lottie.json'),
        ]
        for n in default_nfts:
            cur.execute("""
            INSERT OR REPLACE INTO nft_catalog (id, name, price_ton, rarity, icon, lottie_url)
            VALUES (?, ?, ?, ?, ?, ?)
            """, n)

        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise
    finally:
        conn.close()


def get_bot_kv(key: str) -> Optional[str]:
    conn = get_db()
    try:
        row = conn.execute("SELECT v FROM bot_kv WHERE k = ?", (key,)).fetchone()
        return str(row["v"]) if row else None
    finally:
        conn.close()


def set_bot_kv(key: str, val: str) -> None:
    conn = get_db()
    try:
        conn.execute("BEGIN IMMEDIATE")
        conn.execute("INSERT OR REPLACE INTO bot_kv (k, v) VALUES (?, ?)", (key, val))
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise
    finally:
        conn.close()


def register_or_update_user(
    tg_id: int,
    username: str = "",
    first_name: str = "Player",
    photo_url: str = "",
    ref_by: Optional[int] = None
) -> Dict[str, Any]:
    now = int(time.time())
    conn = get_db()
    try:
        conn.execute("BEGIN IMMEDIATE")
        cur = conn.cursor()
        cur.execute("SELECT * FROM users WHERE tg_id = ?", (tg_id,))
        row = cur.fetchone()
        ref_rewarded_to: Optional[int] = None

        if not row:
            valid_ref = ref_by if (ref_by and ref_by != tg_id) else None
            cur.execute("""
            INSERT INTO users (tg_id, username, first_name, photo_url, balance, tickets, referred_by, created_at)
            VALUES (?, ?, ?, ?, 0.0, 0, ?, ?)
            """, (tg_id, username or "", first_name or "Player", photo_url or "", valid_ref, now))
            if valid_ref:
                cur.execute("SELECT ref_count FROM users WHERE tg_id = ?", (valid_ref,))
                r_user = cur.fetchone()
                if r_user and int(r_user["ref_count"]) < 5:
                    cur.execute("UPDATE users SET ref_count = ref_count + 1, tickets = tickets + 2 WHERE tg_id = ?", (valid_ref,))
                    ref_rewarded_to = valid_ref
        else:
            cur.execute("""
            UPDATE users SET username = ?, first_name = ?, photo_url = ? WHERE tg_id = ?
            """, (
                username if username else row["username"],
                first_name if first_name else row["first_name"],
                photo_url if photo_url else row["photo_url"],
                tg_id
            ))

        conn.execute("COMMIT")
        cur.execute("SELECT * FROM users WHERE tg_id = ?", (tg_id,))
        user_dict = dict(cur.fetchone())
        user_dict["ref_rewarded_to"] = ref_rewarded_to
        return user_dict
    except Exception:
        conn.execute("ROLLBACK")
        raise
    finally:
        conn.close()


def confirm_deposit_atomic(dep_id: int, tx_hash: str) -> Dict[str, Any]:

    conn = get_db()
    try:
        conn.execute("BEGIN IMMEDIATE")
        cur = conn.cursor()
        cur.execute("SELECT * FROM deposits WHERE id = ?", (dep_id,))
        dep = cur.fetchone()
        if not dep:
            conn.execute("ROLLBACK")
            return {"ok": False, "error": "not_found"}
        if dep["status"] == "confirmed":
            conn.execute("ROLLBACK")
            return {"ok": True, "already_confirmed": True, "amount": float(dep["exact_amount"])}


        cur.execute("SELECT id FROM deposits WHERE tx_hash = ? AND id != ?", (tx_hash, dep_id))
        if cur.fetchone():
            conn.execute("ROLLBACK")
            return {"ok": False, "error": "duplicate_tx"}

        cur.execute(
            "UPDATE deposits SET status = 'confirmed', tx_hash = ? WHERE id = ? AND status = 'pending'",
            (tx_hash, dep_id),
        )
        if cur.rowcount != 1:
            conn.execute("ROLLBACK")
            return {"ok": True, "already_confirmed": True, "amount": float(dep["exact_amount"])}

        exact_amt = float(dep["exact_amount"])
        tg_id = int(dep["tg_id"])
        cur.execute("UPDATE users SET balance = ROUND(balance + ?, 4) WHERE tg_id = ?", (exact_amt, tg_id))

        cur.execute("SELECT referred_by FROM users WHERE tg_id = ?", (tg_id,))
        u_row = cur.fetchone()
        if u_row and u_row["referred_by"]:
            ref_id = int(u_row["referred_by"])
            cur.execute("SELECT ref_dep_rewards FROM users WHERE tg_id = ?", (ref_id,))
            ref_row = cur.fetchone()
            if ref_row and int(ref_row["ref_dep_rewards"]) < 5:
                bonus_ton = round(exact_amt * 0.10, 4)
                cur.execute("""
                UPDATE users SET balance = ROUND(balance + ?, 4),
                                 ref_dep_rewards = ref_dep_rewards + 1,
                                 ref_earned_ton = ROUND(ref_earned_ton + ?, 4)
                WHERE tg_id = ?
                """, (bonus_ton, bonus_ton, ref_id))

        conn.execute("COMMIT")
        return {"ok": True, "already_confirmed": False, "amount": exact_amt, "tx_hash": tx_hash}
    except Exception:
        conn.execute("ROLLBACK")
        raise
    finally:
        conn.close()


def claim_daily_ticket_24h(tg_id: int) -> Dict[str, Any]:
    now = int(time.time())
    cooldown = 24 * 3600
    conn = get_db()
    try:
        conn.execute("BEGIN IMMEDIATE")
        cur = conn.cursor()
        cur.execute("SELECT tickets, last_daily_ts FROM users WHERE tg_id = ?", (tg_id,))
        row = cur.fetchone()
        if not row:
            conn.execute("ROLLBACK")
            return {"ok": False, "message": "Avval /start bosing."}
        elapsed = now - int(row["last_daily_ts"] or 0)
        if elapsed < cooldown:
            rem = cooldown - elapsed
            h = rem // 3600
            m = (rem % 3600) // 60
            conn.execute("ROLLBACK")
            return {"ok": False, "message": f"Kunlik bilet har 24 soatda 1 marta beriladi. Qolgan vaqt: {h} soat {m} daqiqa."}

        cur.execute("UPDATE users SET tickets = tickets + 1, last_daily_ts = ? WHERE tg_id = ?", (now, tg_id))
        conn.execute("COMMIT")
        cur.execute("SELECT tickets FROM users WHERE tg_id = ?", (tg_id,))
        new_tickets = cur.fetchone()["tickets"]
        return {"ok": True, "tickets": new_tickets}
    except Exception:
        conn.execute("ROLLBACK")
        raise
    finally:
        conn.close()


import json as _json
import random as _random

DEFAULT_GAME_KEYS = ("pvp", "crash", "roulette", "dice", "mines", "plinko", "contests")


def _ensure_sequences(cur) -> None:
    for gk in DEFAULT_GAME_KEYS:
        cur.execute("INSERT OR IGNORE INTO global_sequences (game_key, seq) VALUES (?, 1)", (gk,))


def get_all_sequences() -> Dict[str, int]:
    conn = get_db()
    try:
        cur = conn.cursor()
        _ensure_sequences(cur)
        conn.commit()
        rows = cur.execute("SELECT game_key, seq FROM global_sequences").fetchall()
        return {r["game_key"]: int(r["seq"]) for r in rows}
    finally:
        conn.close()


def get_user_and_shared_histories(tg_id: int) -> Dict[str, list]:
    conn = get_db()
    try:
        cur = conn.cursor()
        out = {k: [] for k in DEFAULT_GAME_KEYS}

        for shared_key in ("pvp", "contests"):
            rows = cur.execute(
                "SELECT payload_json FROM game_histories WHERE game_key = ? ORDER BY id DESC LIMIT 30",
                (shared_key,)
            ).fetchall()
            out[shared_key] = [_json.loads(r["payload_json"]) for r in rows]

        for p_key in ("crash", "roulette", "dice", "mines", "plinko"):
            rows = cur.execute(
                "SELECT payload_json FROM game_histories WHERE game_key = ? AND tg_id = ? ORDER BY id DESC LIMIT 30",
                (p_key, tg_id)
            ).fetchall()
            out[p_key] = [_json.loads(r["payload_json"]) for r in rows]
        return out
    finally:
        conn.close()


def commit_user_game_state(
    tg_id: int,
    balance_delta: Optional[float] = None,
    absolute_balance: Optional[float] = None,
    best_mult: float = 0.0,
    best_win: float = 0.0,
    add_nfts: Optional[list] = None,
    remove_nft_uids: Optional[list] = None,
    game_key: Optional[str] = None,
    increment_seq: bool = False,
    history_item: Optional[dict] = None,
) -> Dict[str, Any]:

    now = int(time.time())
    conn = get_db()
    try:
        conn.execute("BEGIN IMMEDIATE")
        cur = conn.cursor()
        _ensure_sequences(cur)

        cur.execute("SELECT balance, tickets, best_mult, best_win FROM users WHERE tg_id = ?", (tg_id,))
        u_row = cur.fetchone()
        if not u_row:
            conn.execute("ROLLBACK")
            return {"ok": False, "error": "Foydalanuvchi topilmadi"}

        cur_bal = float(u_row["balance"])
        if balance_delta is not None:
            new_bal = round(max(0.0, cur_bal + float(balance_delta)), 4)
        elif absolute_balance is not None:
            new_bal = round(max(0.0, float(absolute_balance)), 4)
        else:
            new_bal = cur_bal

        cur.execute(
            """UPDATE users
               SET balance = ?,
                   best_mult = MAX(best_mult, ?),
                   best_win = MAX(best_win, ?)
               WHERE tg_id = ?""",
            (new_bal, float(best_mult or 0.0), float(best_win or 0.0), tg_id)
        )

        if remove_nft_uids:
            for uid in remove_nft_uids:
                cur.execute(
                    "UPDATE user_nfts SET status = 'used' WHERE uid = ? AND tg_id = ? AND status = 'owned'",
                    (str(uid), tg_id)
                )

        if add_nfts:
            for nft in add_nfts:
                uid = str(nft.get("uid") or f"srv_nft_{now}_{_random.randint(1000,9999)}")
                cur.execute(
                    """INSERT OR IGNORE INTO user_nfts (uid, tg_id, nft_id, name, price_ton, rarity, icon, lottie_url, status, created_at)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'owned', ?)""",
                    (
                        uid,
                        tg_id,
                        str(nft.get("id", "nft")),
                        str(nft.get("name", "NFT"))[:80],
                        float(nft.get("priceTon", 0.0)),
                        str(nft.get("rarity", "rare")),
                        "",
                        str(nft.get("lottieUrl", "")),
                        now,
                    ),
                )

        assigned_code = None
        if game_key and game_key in DEFAULT_GAME_KEYS:
            if increment_seq:
                cur.execute("SELECT seq FROM global_sequences WHERE game_key = ?", (game_key,))
                seq_row = cur.fetchone()
                cur_seq = int(seq_row["seq"]) if seq_row else 1
                assigned_code = f"#{cur_seq:04d}"
                cur.execute("UPDATE global_sequences SET seq = seq + 1 WHERE game_key = ?", (game_key,))
            if history_item is not None:
                if assigned_code and not history_item.get("code"):
                    history_item["code"] = assigned_code
                cur.execute(
                    """INSERT INTO game_histories (game_key, tg_id, round_code, payload_json, created_at)
                       VALUES (?, ?, ?, ?, ?)""",
                    (
                        game_key,
                        0 if game_key in ("pvp", "contests") else tg_id,
                        str(history_item.get("code", assigned_code or "#0001")),
                        _json.dumps(history_item, ensure_ascii=False),
                        now,
                    ),
                )

        seqs = {r["game_key"]: int(r["seq"]) for r in cur.execute("SELECT game_key, seq FROM global_sequences").fetchall()}
        nfts = [
            dict(r)
            for r in cur.execute(
                "SELECT uid, nft_id as id, name, price_ton as priceTon, rarity, lottie_url as lottieUrl, status FROM user_nfts WHERE tg_id = ? AND status IN ('owned', 'withdrawing', 'pending_withdraw') ORDER BY created_at DESC",
                (tg_id,),
            ).fetchall()
        ]
        conn.execute("COMMIT")
        return {"ok": True, "balance": new_bal, "seq": seqs, "user_nfts": nfts, "assigned_code": assigned_code}
    except Exception:
        conn.execute("ROLLBACK")
        raise
    finally:
        conn.close()


def _default_pvp_state(cur) -> Dict[str, Any]:

    rows = cur.execute(
        "SELECT id, name, price_ton, rarity, lottie_url FROM nft_catalog WHERE price_ton < 7.0 ORDER BY price_ton DESC LIMIT 20"
    ).fetchall()
    starter_nfts = []
    for i in range(20):
        if rows:
            r = rows[i % len(rows)]
            starter_nfts.append({
                "uid": f"axisra_bot_nft_{i+1}",
                "id": r["id"],
                "name": r["name"],
                "priceTon": float(r["price_ton"]),
                "rarity": r["rarity"],
                "lottieUrl": r["lottie_url"] or "",
            })
    return {
        "phase": "waiting",
        "round_seq": 1,
        "countdown_end_ts": 0.0,
        "settle_end_ts": 0.0,
        "participants": [],
        "staked_nfts": [],
        "last_result": None,
        "bot": {
            "tg_id": 999000111,
            "name": "AXISRA",
            "isBot": True,
            "balance": 1000.0,
            "nfts": starter_nfts,
        },
    }


def _recompute_pvp_zones_server(participants: list) -> None:
    total = sum(float(p["bet"]) for p in participants)
    cursor_x = 0.0
    W = 340.0
    for idx, p in enumerate(participants):
        share = (float(p["bet"]) / total) if total > 0 else (1.0 / max(1, len(participants)))
        p["pct"] = round(share * 100.0, 1)
        p["startX"] = round(cursor_x, 2)
        p["endX"] = W if idx == len(participants) - 1 else round(cursor_x + share * W, 2)
        cursor_x = p["endX"]


def _spawn_axisra_bot_bet_in_state(cur, st: Dict[str, Any]) -> None:
    bot = st["bot"]

    recent_rows = cur.execute(
        "SELECT payload_json FROM game_histories WHERE game_key = 'pvp' ORDER BY id DESC LIMIT 5"
    ).fetchall()
    recent = [_json.loads(r["payload_json"]) for r in recent_rows]
    avg_pot = (sum(float(h.get("totalPot", 0)) for h in recent) / len(recent)) if recent else 0.0
    had_nft_recently = any(bool(h.get("hadNft")) for h in recent)
    is_hot = avg_pot >= 8.0 or had_nft_recently

    eligible_nfts = [n for n in bot.get("nfts", []) if float(n.get("priceTon", 0)) < 8.0]
    want_nft = bool(eligible_nfts) and _random.random() < (0.55 if is_hot else 0.35)

    bet_ton = 0.0
    bet_nft = None
    if want_nft:
        pool = (
            [n for n in eligible_nfts if 5.0 <= float(n["priceTon"]) < 8.0]
            if is_hot
            else [n for n in eligible_nfts if float(n["priceTon"]) < 5.5]
        ) or eligible_nfts
        bet_nft = _random.choice(pool)
        bot["nfts"] = [n for n in bot["nfts"] if n["uid"] != bet_nft["uid"]]
        bet_ton = round(float(bet_nft["priceTon"]), 4)
        st["staked_nfts"].append(dict(bet_nft))
    else:
        raw_ton = _random.uniform(5.0, 8.0) if is_hot else _random.uniform(0.5, 3.5)
        bet_ton = round(min(raw_ton, max(0.1, float(bot["balance"])), 8.2), 2)
        bot["balance"] = round(max(0.0, float(bot["balance"]) - bet_ton), 4)

    st["participants"].append({
        "tg_id": 999000111,
        "name": "AXISRA",
        "isBot": True,
        "photo": "",
        "bet": bet_ton,
        "nfts": [bet_nft] if bet_nft else [],
        "colorIdx": len(st["participants"]) % 6,
        "startX": 0.0,
        "endX": 340.0,
        "pct": 50.0,
    })


def pvp_get_or_advance_state() -> Dict[str, Any]:

    now = time.time()
    conn = get_db()
    try:
        conn.execute("BEGIN IMMEDIATE")
        cur = conn.cursor()
        _ensure_sequences(cur)
        row = cur.execute("SELECT state_json FROM pvp_live_state WHERE id = 1").fetchone()
        if row:
            st = _json.loads(row["state_json"])
        else:
            st = _default_pvp_state(cur)

        seq_row = cur.execute("SELECT seq FROM global_sequences WHERE game_key = 'pvp'").fetchone()
        st["round_seq"] = int(seq_row["seq"]) if seq_row else 1


        if st["phase"] == "waiting" and len(st["participants"]) == 1:
            first_ts = float(st.get("first_bet_ts", 0.0))
            if first_ts > 0 and (now - first_ts) >= 5.0:
                _spawn_axisra_bot_bet_in_state(cur, st)
                _recompute_pvp_zones_server(st["participants"])
                st["phase"] = "countdown"
                st["countdown_end_ts"] = now + 15.0


        if st["phase"] == "countdown" and now >= float(st.get("countdown_end_ts", 0.0)) and st["participants"]:
            _recompute_pvp_zones_server(st["participants"])
            stop_x = round(_random.uniform(18.0, 322.0), 2)
            winner = next((p for p in st["participants"] if p["startX"] <= stop_x <= p["endX"]), st["participants"][0])
            total_pot = round(sum(float(p["bet"]) for p in st["participants"]), 4)
            others_pot = max(0.0, total_pot - float(winner["bet"]))
            win_payout = round(float(winner["bet"]) + others_pot * 0.90, 4)

            staked_nfts = list(st.get("staked_nfts", []))
            staked_nfts_total = sum(float(n.get("priceTon", 0)) for n in staked_nfts)
            ton_remainder = round(max(0.0, win_payout - staked_nfts_total), 4)
            round_code = f"#{st['round_seq']:04d}"

            if winner.get("isBot"):
                bot = st["bot"]
                for nft in staked_nfts:
                    bot["nfts"].append({**nft, "uid": f"axisra_bot_won_{int(now)}_{_random.randint(100,999)}"})
                bot["balance"] = round(float(bot["balance"]) + ton_remainder, 4)
            else:
                w_id = int(winner["tg_id"])
                eq_mult = round(win_payout / max(0.1, float(winner["bet"])), 2)
                if ton_remainder > 0:
                    cur.execute(
                        "UPDATE users SET balance = ROUND(balance + ?, 4), best_mult = MAX(best_mult, ?), best_win = MAX(best_win, ?) WHERE tg_id = ?",
                        (ton_remainder, eq_mult, win_payout, w_id),
                    )
                else:
                    cur.execute(
                        "UPDATE users SET best_mult = MAX(best_mult, ?), best_win = MAX(best_win, ?) WHERE tg_id = ?",
                        (eq_mult, win_payout, w_id),
                    )
                for nft in staked_nfts:
                    cur.execute(
                        """INSERT OR IGNORE INTO user_nfts (uid, tg_id, nft_id, name, price_ton, rarity, icon, lottie_url, status, created_at)
                           VALUES (?, ?, ?, ?, ?, ?, '', ?, 'owned', ?)""",
                        (
                            f"pvp_nft_{int(now)}_{_random.randint(1000,9999)}",
                            w_id,
                            str(nft.get("id", "nft")),
                            str(nft.get("name", "NFT"))[:80],
                            float(nft.get("priceTon", 0.0)),
                            str(nft.get("rarity", "rare")),
                            str(nft.get("lottieUrl", "")),
                            int(now),
                        ),
                    )

            def _mask(nm: str) -> str:
                s = (nm or "Pl").strip()
                return (s[:2] + "***") if len(s) >= 2 else (s + "***")

            hist_item = {
                "code": round_code,
                "totalPot": total_pot,
                "hadNft": len(staked_nfts) > 0,
                "winnerName": "AXISRA (BOT)" if winner.get("isBot") else _mask(winner.get("name", "")),
                "winnerPhoto": winner.get("photo", ""),
                "winAmount": win_payout,
                "participants": [
                    {
                        "maskedName": "AXISRA (BOT)" if pt.get("isBot") else _mask(pt.get("name", "")),
                        "photo": pt.get("photo", ""),
                        "bet": pt["bet"],
                        "pct": pt["pct"],
                        "colorIdx": pt.get("colorIdx", 0),
                    }
                    for pt in st["participants"]
                ],
                "ts": int(now * 1000),
            }
            cur.execute(
                "INSERT INTO game_histories (game_key, tg_id, round_code, payload_json, created_at) VALUES ('pvp', 0, ?, ?, ?)",
                (round_code, _json.dumps(hist_item, ensure_ascii=False), int(now)),
            )
            cur.execute(
                "INSERT INTO live_feed (game, tg_id, player_name, photo_url, amount_ton, detail, created_at) VALUES ('PvP', ?, ?, ?, ?, ?, ?)",
                (int(winner["tg_id"]), "AXISRA" if winner.get("isBot") else winner.get("name", "Player"), winner.get("photo", ""), win_payout, f"{winner['pct']}%", int(now)),
            )
            cur.execute("UPDATE global_sequences SET seq = seq + 1 WHERE game_key = 'pvp'")

            st["last_result"] = {
                "round_code": round_code,
                "stop_x": stop_x,
                "winner": winner,
                "win_payout": win_payout,
                "ton_remainder": ton_remainder,
                "won_nfts": staked_nfts,
                "participants": list(st["participants"]),
                "settled_at": now,
            }
            st["phase"] = "settled"
            st["settle_end_ts"] = now + 7.5
            st["round_seq"] = st["round_seq"] + 1


        if st["phase"] == "settled" and now >= float(st.get("settle_end_ts", 0.0)):
            st["phase"] = "waiting"
            st["participants"] = []
            st["staked_nfts"] = []
            st["countdown_end_ts"] = 0.0
            st["first_bet_ts"] = 0.0

        cur.execute(
            "INSERT OR REPLACE INTO pvp_live_state (id, state_json, updated_at) VALUES (1, ?, ?)",
            (_json.dumps(st, ensure_ascii=False), int(now)),
        )
        conn.execute("COMMIT")

        time_left = max(0.0, round(float(st.get("countdown_end_ts", 0.0)) - now, 1)) if st["phase"] == "countdown" else 15.0
        return {
            "ok": True,
            "server_now": now,
            "phase": st["phase"],
            "round_seq": st["round_seq"],
            "time_left": time_left,
            "participants": st["participants"],
            "staked_nfts": st["staked_nfts"],
            "last_result": st["last_result"],
        }
    except Exception:
        conn.execute("ROLLBACK")
        raise
    finally:
        conn.close()


def pvp_place_bet_atomic(u: Dict[str, Any], bet_ton: float = 0.0, nft_uid: str = "") -> Dict[str, Any]:

    now = time.time()

    pvp_get_or_advance_state()

    conn = get_db()
    try:
        conn.execute("BEGIN IMMEDIATE")
        cur = conn.cursor()
        _ensure_sequences(cur)

        row = cur.execute("SELECT state_json FROM pvp_live_state WHERE id = 1").fetchone()
        st = _json.loads(row["state_json"]) if row else _default_pvp_state(cur)

        if st["phase"] == "settled":
            conn.execute("ROLLBACK")
            return {"ok": False, "error": "Raund yakunlanmoqda, 2 soniya kuting..."}
        if st["phase"] == "countdown" and (float(st.get("countdown_end_ts", 0.0)) - now) <= 3.0:
            conn.execute("ROLLBACK")
            return {"ok": False, "error": "Oxirgi 3 soniyada stavka yopilgan!"}

        tg_id = int(u["tg_id"])
        u_row = cur.execute("SELECT balance, is_banned FROM users WHERE tg_id = ?", (tg_id,)).fetchone()
        if not u_row or u_row["is_banned"]:
            conn.execute("ROLLBACK")
            return {"ok": False, "error": "Foydalanuvchi topilmadi yoki bloklangan."}

        staked_nft_obj = None
        actual_bet_ton = 0.0

        if nft_uid:
            n_row = cur.execute(
                "SELECT uid, nft_id as id, name, price_ton as priceTon, rarity, lottie_url as lottieUrl FROM user_nfts WHERE uid = ? AND tg_id = ? AND status = 'owned'",
                (nft_uid, tg_id),
            ).fetchone()
            if not n_row:
                conn.execute("ROLLBACK")
                return {"ok": False, "error": "Tanlangan NFT inventaringizda topilmadi."}
            cur.execute("UPDATE user_nfts SET status = 'used' WHERE uid = ? AND tg_id = ?", (nft_uid, tg_id))
            staked_nft_obj = dict(n_row)
            actual_bet_ton = round(float(n_row["priceTon"]), 4)
            st["staked_nfts"].append(staked_nft_obj)
        else:
            actual_bet_ton = round(float(bet_ton), 4)
            if actual_bet_ton < 0.1:
                conn.execute("ROLLBACK")
                return {"ok": False, "error": "Minimal stavka 0.1 TON (Gram)."}
            if float(u_row["balance"]) < actual_bet_ton:
                conn.execute("ROLLBACK")
                return {"ok": False, "error": "Balans yetarli emas."}
            cur.execute("UPDATE users SET balance = ROUND(balance - ?, 4) WHERE tg_id = ?", (actual_bet_ton, tg_id))

        existing = next((p for p in st["participants"] if int(p["tg_id"]) == tg_id), None)
        if existing:
            existing["bet"] = round(float(existing["bet"]) + actual_bet_ton, 4)
            if staked_nft_obj:
                existing.setdefault("nfts", []).append(staked_nft_obj)
        else:
            st["participants"].append({
                "tg_id": tg_id,
                "name": u.get("first_name") or u.get("username") or "Player",
                "isBot": False,
                "photo": u.get("photo_url") or "",
                "bet": actual_bet_ton,
                "nfts": [staked_nft_obj] if staked_nft_obj else [],
                "colorIdx": len(st["participants"]) % 6,
                "startX": 0.0,
                "endX": 340.0,
                "pct": 100.0,
            })

        if len(st["participants"]) == 1 and not st.get("first_bet_ts"):
            st["first_bet_ts"] = now
        elif len(st["participants"]) >= 2 and st["phase"] == "waiting":
            st["phase"] = "countdown"
            st["countdown_end_ts"] = now + 15.0

        _recompute_pvp_zones_server(st["participants"])
        cur.execute(
            "INSERT OR REPLACE INTO pvp_live_state (id, state_json, updated_at) VALUES (1, ?, ?)",
            (_json.dumps(st, ensure_ascii=False), int(now)),
        )
        new_bal = float(cur.execute("SELECT balance FROM users WHERE tg_id = ?", (tg_id,)).fetchone()["balance"])
        nfts = [
            dict(r)
            for r in cur.execute(
                "SELECT uid, nft_id as id, name, price_ton as priceTon, rarity, lottie_url as lottieUrl, status FROM user_nfts WHERE tg_id = ? AND status IN ('owned', 'withdrawing', 'pending_withdraw') ORDER BY created_at DESC",
                (tg_id,),
            ).fetchall()
        ]
        conn.execute("COMMIT")
        time_left = max(0.0, round(float(st.get("countdown_end_ts", 0.0)) - now, 1)) if st["phase"] == "countdown" else 15.0
        return {
            "ok": True,
            "balance": new_bal,
            "user_nfts": nfts,
            "pvp": {
                "phase": st["phase"],
                "round_seq": st["round_seq"],
                "time_left": time_left,
                "participants": st["participants"],
                "staked_nfts": st["staked_nfts"],
                "last_result": st["last_result"],
            },
        }
    except Exception:
        conn.execute("ROLLBACK")
        raise
    finally:
        conn.close()


def list_and_advance_contests() -> list:

    now = int(time.time())
    conn = get_db()
    try:
        conn.execute("BEGIN IMMEDIATE")
        cur = conn.cursor()
        rows = cur.execute("SELECT * FROM contests ORDER BY id DESC LIMIT 30").fetchall()
        result = []
        for r in rows:
            c = dict(r)
            entries = _json.loads(c.get("entries_json") or "{}")
            winners = _json.loads(c.get("winners_json") or "[]")
            if c["status"] == "active" and int(c["end_ts"] or 0) <= now:

                pool = []
                for uid_str, info in entries.items():
                    t_cnt = int(info.get("tickets", 0))
                    if t_cnt > 0:
                        pool.append((int(uid_str), info.get("name", "Player"), t_cnt))
                chosen = []
                w_cnt = max(1, int(c.get("winners_count") or 1))
                prize_each = round(float(c.get("prize_ton") or 0.0) / w_cnt, 4)
                rem_pool = list(pool)
                while len(chosen) < w_cnt and rem_pool:
                    tot_w = sum(x[2] for x in rem_pool)
                    pick_r = _random.uniform(0, tot_w)
                    acc = 0.0
                    win_idx = 0
                    for idx, item in enumerate(rem_pool):
                        acc += item[2]
                        if pick_r <= acc:
                            win_idx = idx
                            break
                    w_uid, w_name, w_tix = rem_pool.pop(win_idx)
                    chosen.append({"tg_id": w_uid, "name": w_name, "tickets": w_tix, "prize": prize_each})
                    if prize_each > 0:
                        cur.execute(
                            "UPDATE users SET balance = ROUND(balance + ?, 4), contest_wins = contest_wins + 1 WHERE tg_id = ?",
                            (prize_each, w_uid),
                        )
                c["status"] = "finished"
                winners = chosen
                cur.execute(
                    "UPDATE contests SET status = 'finished', winners_json = ? WHERE id = ?",
                    (_json.dumps(winners, ensure_ascii=False), c["id"]),
                )
            total_tickets = sum(int(v.get("tickets", 0)) for v in entries.values())
            result.append({
                "id": c["id"],
                "code": c["code"] or f"#{c['id']:04d}",
                "title": c["title"],
                "description": c["description"] or "",
                "prizeTon": float(c["prize_ton"] or 0.0),
                "winnersCount": int(c["winners_count"] or 1),
                "endTs": int(c["end_ts"] or 0) * 1000,
                "status": c["status"],
                "totalTickets": total_tickets,
                "participantsCount": len(entries),
                "entries": entries,
                "winners": winners,
            })
        conn.execute("COMMIT")
        return result
    except Exception:
        conn.execute("ROLLBACK")
        raise
    finally:
        conn.close()


def create_contest_db(title: str, description: str, prize_ton: float, winners_count: int, duration_minutes: int) -> Dict[str, Any]:
    now = int(time.time())
    end_ts = now + max(1, int(duration_minutes)) * 60
    conn = get_db()
    try:
        conn.execute("BEGIN IMMEDIATE")
        cur = conn.cursor()
        _ensure_sequences(cur)
        seq_row = cur.execute("SELECT seq FROM global_sequences WHERE game_key = 'contests'").fetchone()
        seq = int(seq_row["seq"]) if seq_row else 1
        code = f"#{seq:04d}"
        cur.execute("UPDATE global_sequences SET seq = seq + 1 WHERE game_key = 'contests'")
        cur.execute(
            """INSERT INTO contests (code, title, description, prize_ton, winners_count, end_ts, status, entries_json, winners_json, created_at)
               VALUES (?, ?, ?, ?, ?, ?, 'active', '{}', '[]', ?)""",
            (code, title[:80], description[:240], round(float(prize_ton), 4), max(1, int(winners_count)), end_ts, now),
        )
        cid = cur.lastrowid
        conn.execute("COMMIT")
        return {"ok": True, "id": cid, "code": code}
    except Exception:
        conn.execute("ROLLBACK")
        raise
    finally:
        conn.close()


def bet_contest_tickets_db(tg_id: int, display_name: str, contest_id: int, count: int) -> Dict[str, Any]:
    if count <= 0:
        return {"ok": False, "error": "Bilet miqdori kamida 1 bo'lishi kerak."}
    conn = get_db()
    try:
        conn.execute("BEGIN IMMEDIATE")
        cur = conn.cursor()
        u = cur.execute("SELECT tickets, is_banned FROM users WHERE tg_id = ?", (tg_id,)).fetchone()
        if not u or u["is_banned"]:
            conn.execute("ROLLBACK")
            return {"ok": False, "error": "Foydalanuvchi topilmadi."}
        if int(u["tickets"]) < count:
            conn.execute("ROLLBACK")
            return {"ok": False, "error": "Bo'sh biletlar yetarli emas."}
        c = cur.execute("SELECT id, code, status, entries_json FROM contests WHERE id = ?", (contest_id,)).fetchone()
        if not c or c["status"] != "active":
            conn.execute("ROLLBACK")
            return {"ok": False, "error": "Konkurs faol emas."}
        entries = _json.loads(c["entries_json"] or "{}")
        key = str(tg_id)
        prev = entries.get(key, {"name": display_name, "tickets": 0})
        prev["name"] = display_name
        prev["tickets"] = int(prev.get("tickets", 0)) + count
        entries[key] = prev
        cur.execute("UPDATE users SET tickets = tickets - ? WHERE tg_id = ?", (count, tg_id))
        cur.execute("UPDATE contests SET entries_json = ? WHERE id = ?", (_json.dumps(entries, ensure_ascii=False), contest_id))
        new_tickets = int(cur.execute("SELECT tickets FROM users WHERE tg_id = ?", (tg_id,)).fetchone()["tickets"])
        conn.execute("COMMIT")
        return {"ok": True, "tickets": new_tickets, "code": c["code"], "my_tickets": prev["tickets"]}
    except Exception:
        conn.execute("ROLLBACK")
        raise
    finally:
        conn.close()


def reset_all_user_facing_data_db() -> Dict[str, Any]:

    conn = get_db()
    try:
        conn.execute("BEGIN IMMEDIATE")
        cur = conn.cursor()
        cur.execute("UPDATE users SET balance = 0.0, tickets = 0, best_mult = 0.0, best_win = 0.0, contest_wins = 0, ref_earned_ton = 0.0")
        cur.execute("DELETE FROM user_nfts")
        cur.execute("DELETE FROM game_histories")
        cur.execute("DELETE FROM live_feed")
        cur.execute("DELETE FROM pvp_live_state")
        cur.execute("DELETE FROM contests")
        cur.execute("UPDATE global_sequences SET seq = 1")
        conn.execute("COMMIT")
        return {"ok": True}
    except Exception:
        conn.execute("ROLLBACK")
        raise
    finally:
        conn.close()
