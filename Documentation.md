# Veyra game guide

[Command reference](#command-reference) · [Jobs](#jobs-and-energy) · [Trading](#inventory-and-trading) · [Crafting](#crafting-and-alchemy) · [Lootboxes](#lootboxes) · [Combat](#combat-and-gear) · [Quests](#quests) · [Progression](#progression-and-referrals) · [Games](#games-and-events) · [Developer reference](#developer-reference)

## First session

1. **Make friends.** Joining the guild can trigger a welcome in `#welcum` and invite tracking. Registration happens separately. Send `!helloVeyra` and answer **Yes** in the same channel within 30 seconds. Answering No or letting the prompt expire leaves you free to try again.
2. **Unpack.** New players start with 150 energy, a Training Blade shard, one Purple Flowers item, two Bags of Gold and level 1 inventory and pockets. Each `!use Bag of Gold` adds 100G to the wallet. Repeating `!helloVeyra` checks friendship without awarding more gifts.
3. **Pick a goal.** Check `/quest` before spending energy. Try `/work knight` for gold or `/work digger` for a chance at a lootbox. See `/check wallet` and `/check inventory` for the results.
4. **Practice if you want.** Choose Battle in `/tutorial`. The five scripted rounds teach Attack, Block, Counter, Recover and Cast with practice gear. Only one lesson can run per player. Two minutes of inactivity ends it and clears its controls. Start again from round one. Completion is saved and the lesson is replayable. No tutorial reward is attached. A reminder before `/battle` does not block the challenge.

## Command reference

Use commands in a permitted guild channel. DMs carry notifications. Before registration, use `!helloVeyra` or `/help`. Prefix commands ignore case. A typo at the start of a message can automatically run the closest matching prefix command. Only `!flipcoin` can also run inside a sentence such as “Should I buy a burger? !flipcoin”.

Angle brackets indicate a required value and square brackets indicate an optional one. Choose users and slash options in Discord. Use spaces in multiword prefix arguments, for example `!buy Rabbit Foot 2`.

### Prefix commands

| Command | Purpose |
|---|---|
| `!helloVeyra` | Register or check your friendship title and progress |
| `!info <item>` | Read an item's description |
| `!use <item>` | Consume one item |
| `!buy <item> <quantity>` | Buy from the daily shop |
| `!sell <item> <quantity>` | Sell an item wanted today or sell metal bars at fixed rates |
| `!open <box>` | Open one Wooden, Stone, Iron or Platinum Box |
| `!unlock <building>` | Buy the first level |
| `!upgrade <building>` | Buy the next level |
| `!ping` | Check that Veyra responds |
| `!flipcoin` | Flip a coin for free |
| `!play` | Start the four-stage guessing game |
| `!solve_wordle` | Get Wordle suggestions in a thread |
| `!bet <animal> <gold>` | Enter an open animal race |
| `!buychips <pack_id>` | Exchange gold for a chip pack shown in `/casino` |
| `!cashout <pack_id>` | Exchange chips for a gold offer shown in `/casino` |

### Slash commands

| Command | Purpose |
|---|---|
| `/help` | Browse command categories |
| `/commandhelp <command_name>` | Look up usage and examples |
| `/details <topic>` | Read a guide to one system |
| `/tutorial battle` | Start or replay the optional battle lesson |
| `/introduction` | Fill in a form to post to a configured introduction channel |
| `/profile` | Browse your profile |
| `/invite` | View referral progress and milestones |
| `/check wallet` | Gold and chips |
| `/check energy` | Current energy and regeneration cap |
| `/check inventory [category]` | Browse or filter items |
| `/check exp` | Level and EXP |
| `/check smelter`, `/check brewing_stand` | Building capabilities |
| `/check pockets` | Inventory and stack limits |
| `/check status` | Active potion effect and strain |
| `/work knight`, `/work digger`, `/work miner`, `/work explorer` | Spend energy on a job |
| `/work thief <target>` | Attempt a robbery |
| `/shop` | Today's stock and buyback offers |
| `/transfer_gold <target_user> <amount>` | Send gold to a player or give gold to Veyra |
| `/transfer_item <target> <item_name> <amount>` | Give an item to a player or Veyra |
| `/find_item <item_name>` | Pay 25G for a recognized item's current sources |
| `/create_listing <item_name> <quantity> <price>` | List items at a price per unit |
| `/loadmarketplace` | Browse listings |
| `/buy_from_marketplace <listing_id> <quantity>` | Buy from a listing |
| `/delete_listing <listing_id>` | Cancel your listing and retrieve remaining stock |
| `/smelt <bar_name> <amount>` | Convert ore and coal into bars |
| `/brew <potion_name>` | Craft a potion by name or recipe ID |
| `/quest` | View, skip or claim a timed objective |
| `/leaderboard` | See the richest players |
| `/loadout` | Select an owned weapon and spell |
| `/campaign [delay]` | Fight the current stage with an optional 3–30 second delay between rounds |
| `/open_to_battle` | Join free PvP matchmaking |
| `/battle <target> <bet>` | Challenge another player for a positive gold stake |
| `/wordle_hint` | Suggest a word using up to five guess and feedback pairs |
| `/start_race` | Start an animal race |
| `/casino` | View today's chip packs and cashout options |
| `/gamble flipcoin <bet> <choice>` | Pick Heads or Tails |
| `/gamble roulette <bet> <number>` | Pick 0–9 |
| `/gamble slots <bet>` | Spin three reels |
| `/gamble dungeon <bet> <area>` | Choose Caves, Tunnels, Ruins, Lair or Abyss |

## Jobs and energy

Energy regenerates by 1 every six minutes up to **35 + 15 × level**. Level 1 has a natural cap of 50. Starter energy and other grants can exceed the cap. Regeneration leaves overflow intact. Bread grants 100 energy.

| Job | Energy | Outcome per attempt |
|---|---:|---|
| Knight | 55 | 40–90G |
| Digger | 70 | 27% for 20G, 35% Wooden Box, 25% Stone Box, 10% Iron Box, 3% Platinum Box |
| Miner | 70 | 10% for 25G, 27% Coal, 30% Copper Ore, 21% Iron Ore, 12% Silver Ore |
| Explorer | 20 | One ordinary item, 85% Rare or 15% Common. Gear shards are excluded. |
| Thief | 69 | A chance at gold or a 30G fine |

Miner rolls the quantity independently for mineral rewards. The normal vein gives 3–6 units (97%) and the large vein gives 12–20 (3%). Leave space for minerals and Explorer finds before spending energy.

### Thief

Target another registered player. You need **30G on hand** to cover a possible fine. An invalid target, an active shield, insufficient gold for the fine or insufficient energy prevents the attempt. Targeting someone with less than 100G wastes 69 energy without triggering a roll or using Luck I.

| Outcome | Thief | Target |
|---|---|---|
| Success | Gains 5–10% of the target's starting gold, capped at 300G. Counts as a completed job. | Loses 1% of starting gold, capped at **1,000G**. Gains six hours of protection against everyone. |
| Failure | Pays 30G | Keeps all gold and receives no shield |

Amounts round down. The two wallet changes are calculated independently. At 2,000G, a target loses 20G on a successful 7.5% roll and the thief gains 150G. Even a target with 1,000,000G loses at most 1,000G.

The base success chance is 50%. **Potion of Luck I** raises it to 90% and the thief's reward cap to 500G for the next actual roll, win or lose. It leaves the target's loss formula unchanged. Protection persists across restarts.

## Inventory and trading

Inventory level controls the number of distinct item types. Levels 1–7 grant 20, 30, 40, 55, 60, 68 and 70 slots. Pockets control the quantity per stack. Some system rewards allow overflow.

| Pockets | Items | Potions | Minerals | Boxes | Shards |
|---|---:|---:|---:|---:|---:|
| 1 | 10 | 1 | 20 | 2 | 50 |
| 2 | 20 | 2 | 30 | 5 | 100 |
| 3 | 40 | 3 | 35 | 10 | 200 |
| 4 | 50 | 4 | 40 | 12 | 300 |
| 5 | 100 | 5 | 50 | 15 | 500 |

**Transfers.** The sender pays the amount entered. The recipient gets that amount minus a 5% fee rounded down. Sending 19G delivers 19G, while 20G delivers 19G. Gifts to Veyra follow the [friendship rules](#progression-and-referrals).

**Daily shop.** The shop selects up to six Common, Rare or Epic items, then up to five different buyback items including possible Legendaries. Both lists rotate at midnight UTC. The fifth buyback slot gets a 1.3–2.2× multiplier rounded down.

| Rarity | Standard price range |
|---|---:|
| Common | 5–10G |
| Rare | 15–22G |
| Epic | 50–70G |
| Legendary | 200–280G for buyback |

A fixed catalogue price overrides the range when buying from the shop. Buyback uses rarity. The shop does not stock Bread, Hint Keys, Potions of EXP or Jars of EXP for purchase. Bag of Gold and gear shards are excluded from both lists. Bars have their own sale prices.

**Marketplace.** Each seller can have four active listings and create up to two per hour. Listing takes the items out of your inventory. Buyers pay the listed unit price times quantity. The seller receives 93% of the total rounded down. Keep room to reclaim stock before cancelling. Account-bound shards cannot be listed or transferred.

## Crafting and alchemy

### Smelting

Use `!unlock smelter`, then `/smelt copper 1` to make one Copper Bar. Each bar consumes five matching ores and the coal below. Use `!sell Copper Bar 1` to sell it. Use `!upgrade smelter` to raise the building's level.

| Smelter level | Metals | Coal per bar |
|---|---|---:|
| 1 | Copper | 5 |
| 2–3 | Copper, Iron | 4 |
| 4 | Copper, Iron | 3 |
| 5 | Copper, Iron, Silver | 3 |
| 6 | Copper, Iron, Silver | 2 |
| 7 | Copper, Iron, Silver | 1 |

Fixed sale prices are 50G for Copper, 150G for Iron and 450G for Silver.

### Brewing

Use `!unlock brewing stand` and raise its level to the recipe tier or higher. `/brew 195` makes one Potion of Luck I. Each recipe needs **one Empty Flask** plus the listed ingredients. Use `!use Potion of Luck I` to drink it.

| Potion | ID | Tier | Additional ingredients | Effect |
|---|---:|---:|---|---|
| Faster Recovery I | 192 | 1 | 4 Coal, 6 Copper Ore, 2 Deer Horn | 2 energy per tick for 18 hours, +35 strain |
| Faster Recovery II | 193 | 2 | 5 Coal, 30 Copper Ore, 6 Iron Ore, 4 Mana Berries | 5 energy per tick for 10 hours, +52 strain |
| Faster Recovery III | 194 | 3 | 11 Coal, 1 Iron Bar, 6 Silver Ore, 1 Dragon Egg | 150–200 energy immediately |
| Luck I | 195 | 1 | 1 Rabbit Foot, 4 Scraps | Next robbery roll within 24 hours gets improved odds and cap, +32 strain |
| Luck II | 196 | 2 | 4 Rabbit Foot, 2 Slime in jar, 7 Apples | Next casino loss within 24 hours costs 90% of the usual chips rounded down, +62 strain |
| Luck III | 197 | 3 | 8 Rabbit Foot, 5 Shiny Rugs, 10 Ancient Cheese, 3 Abyssal Feather | Transforms one Iron Box immediately into Platinum (80%) or Stone (20%) |
| Love I | 198 | 1 | 20 Apples, 9 Rare Candy, 5 Lanter | Social gift |
| Hatred I | 199 | 2 | 9 Coal, 16 Iron Ore, 20 Silver Ore | Social gift |

Timed potions replace the current effect. The current strain is the percentage chance that a timed potion fails, up to 100%. A failed drink consumes the potion. A successful drink adds its strain. Strain decays by one every 25 minutes. Check `/check status` before drinking another.

The instant tier III effects bypass the timed potion system. **Have an Iron Box before using Luck III.** The potion is consumed even if you have no box. Gift Love and Hatred with `/transfer_item`. Using them yourself spends the item without a buff.

## Lootboxes

Use `!open Wooden Box` or another box name. The first roll always gives gold. Each remaining roll picks a rarity and then an eligible ordinary item or gear shard. A box tries up to ten times to find a new item name for each roll. It skips the roll if all attempts fail.

| Box | Gold Range | Rolls | Drop Rates |
|-----|------------|-------|------------|
| **Wooden** | 12-32G | 1-2 (85%/15%) | Common 88%, Rare 10%, Epic 2% |
| **Stone** | 60-122G | 1-2 (60%/40%) | Common 67%, Rare 28%, Epic 5% |
| **Iron** | 200-310G | 1-3 (13%/70%/17%) | Common 48%, Rare 37%, Epic 15% |
| **Platinum** | 400-800G | 3-6 (33%/38%/20%/9%) | Common 21%, Rare 50%, Epic 25%, Legendary 4% |

### Quantity per additional roll

| Box | Common | Rare | Epic | Legendary |
|-----|--------|------|------|-----------|
| Wooden | 1-2 | 1 | 1 | - |
| Stone | 1-3 | 1-2 | 1 | - |
| Iron | 2-5 | 1-3 | 1-2 | - |
| Platinum | 4-7 | 3-6 | 1-3 | 1 |

## Combat and gear

**Free PvP.** Use `/open_to_battle` without arguments. A queued match moves no gold. A win still counts toward battle statistics and PvP quests.

**Direct challenge.** Use `/battle @player 100`. The stake is per player. A declined or expired challenge costs nothing. On acceptance, both players must be available and able to fund the stake. The bot reserves both stakes together. The winner receives 90% of the combined pot rounded down, including the return of their own stake. A 100G challenge therefore pays 180G for a net gain of 80G. A double knockout pays neither player. The recovery job refunds expired, unsettled wagers after interruptions.

**Loadout.** Start with a Training Blade and no spell. Equip gear in `/loadout` by holding at least one matching shard. Equipping leaves the shard in inventory. Losing the last copy of equipped gear removes access on the next loadout check. The fallback is the Training Blade for a missing weapon and no spell for a missing spell. Eligible shards can drop from lootboxes or change hands through trades. The account-bound Grimoire and Claymore come from campaign victories.

### Rounds

Both fighters choose a stance each round. In regular combat a missed 50-second turn defaults to Attack and costs an additional 25 HP. Base stats are 40 HP, 5 attack, 10 defense, 10 speed and 10 mana before weapon bonuses.

| Move | When to use it |
|---|---|
| Attack | Interrupt Recover. In an attack exchange the faster fighter strikes first. |
| Block | Predict Attack to reduce damage and build defense. Speed can affect success. |
| Counter | Read an Attack and reflect damage. A bad read can cost stats. |
| Recover | Restore HP or mana against defensive moves. |
| Cast | Use an equipped spell with enough mana. |

At 10 Frost, the fighter loses half their current HP rounded down. Nightfall reduces one positive stat per tick. Large Heal restores 4 HP per tick when healing is available.

### Weapon bonuses

| Weapon | Attack | HP | Defense | Speed | Mana | Special Effect |
|--------|--------|-----|---------|-------|------|----------------|
| **Training Blade** | +5 | - | - | - | - | +1 Attack on each hit |
| **Moon Slasher** | +2 | +5 | +8 | +3 | +1 | +4 Frost on hit |
| **Dark Blade** | +8 | - | - | - | - | On hit, disables healing for both players |
| **Elephant Hammer** | +3 | +10 | +15 | -1 | - | Full block (no damage taken) |
| **Eternal Tome** | +3 | - | - | - | +5 | On a successful cast, your active spell effects last 3 extra rounds |
| **Veyra's Grimoire** | +2 | - | - | - | +2 | On a successful cast, +4 Mana, -5 HP |
| **Bardok's Claymore** | +10 | - | -10 | -2 | - | Heals Bardok 4 HP on hit (player effect dormant) |

### Spells

| Spell | Mana Cost | Effect |
|-------|-----------|--------|
| **Fireball** | 15 | Deal 16 damage |
| **Nightfall** | 9 | Apply Nightfall status (5 rounds) |
| **Heavyshot** | 16 | Set opponent's HP equal to your HP |
| **Erdtree Blessing** | 14 | Apply Large Heal status to self (4 rounds) |
| **Frostbite** | 6 | +5 Frost to target, -1 Speed |
| **Veil of Darkness** | 10 | Apply Veil of Darkness status for 4 rounds and reduce incoming attack damage by 60% |
| **Earthquake** | 13 | Deal 5 damage, shatter defense (set to 0), -3 Speed |

### Campaign

Use `/campaign` to fight the current opponent with your equipped gear. The optional delay controls the pause between rounds. A win grants the stage reward and advances your saved stage. Clearing stage 15 sets stage 16, the completion marker. Campaign wins use their own event and do not count toward PvP win quests.

| Stage | Enemy | Weapon | Spell | Extra HP / mana | Reward for clearing |
|---:|---|---|---|---|---|
| 1 | Veyra | Training Blade | Fireball | −25 / −5 | 40G |
| 2 | Veyra | Moon Slasher | Frostbite | −10 / −2 | Wooden Box |
| 3 | Veyra | Training Blade | Erdtree Blessing | 0 / 0 | 100G |
| 4 | Veyra | Moon Slasher | Frostbite | +5 / 0 | 250G |
| 5 | Veyra | Elephant Hammer | Erdtree Blessing | +5 / 0 | 2 Stone Boxes |
| 6 | Veyra | Eternal Tome | Nightfall | +10 / +5 | 4 Bread |
| 7 | Veyra | Training Blade | Heavyshot | +15 / +5 | 5 Hint Keys |
| 8 | Veyra | Dark Blade | Fireball | +15 / 0 | 2 Iron Boxes |
| 9 | Veyra | Moon Slasher | Frostbite | +22 / +8 | Platinum Box |
| 10 | Veyra | Veyra's Grimoire | Veil of Darkness | +25 / +10 | Veyra's Grimoire shard |
| 11 | Bardok | Bardok's Claymore | Nightfall | +10 / +5 | Potion of Faster Recovery II |
| 12 | Bardok | Bardok's Claymore | Earthquake | +15 / +15 | 5 Empty Flasks |
| 13 | Bardok | Bardok's Claymore | Earthquake | +5 / +5 | 3 Hint Keys |
| 14 | Bardok | Bardok's Claymore | Earthquake | +5 / +10 | 2 Potions of Luck III |
| 15 | Bardok | Moon Slasher | Fireball | +10 / +15 | Bardok's Claymore shard and Potion of Hatred I |

The last three arenas change the fight. Stage 13 gives Bardok 20 attack when your two most recent stances match. Stage 14 costs you 3 HP each round. Stage 15 adds one Frost per round.

The opponent's spell is part of their loadout. For example, clearing stage 10 awards the Grimoire. Veil of Darkness requires its own spell shard.

## Quests

Use `/quest` to see your current objective, remaining time, progress and reward. Complete it before expiry, then press **Claim Reward**. Gold, EXP, items and the claim flag commit together. A second claim cannot pay again. An expired objective offers **Get New Quest**. **Skip Quest** costs 88G. Run `/quest` again after skipping.

| Quest | Target | Time limit |
|---|---|---:|
| Seasoned Warrior | Win 7 PvP battles | 24 hours |
| Unstoppable | Win 5 PvP battles in a row | 24 hours |
| First Blood | Win 3 PvP battles | 4 hours |
| Hard Worker | Complete 5 jobs | 15 hours |
| Gold Grinder | Earn 500G | 7 hours |
| Pocket Change | Earn 200G | 4 hours |
| Big Spender | Spend 1,000G | 24 hours |
| Market Merchant | Sell 7 units on the marketplace | 24 hours |
| Bargain Hunter | Buy 3 units on the marketplace | 12 hours |
| Loot Hunter | Open 3 boxes | 24 hours |
| Box Addict | Open 7 boxes | 4 hours |
| Apprentice Smelter | Smelt 5 bars | 3 hours |
| Potion Brewer | Brew 3 potions | 24 hours |
| High Roller | Play 5 casino games | 2 hours |

## Progression and referrals

**Player EXP.** Eligible chat messages grant 1–2 EXP on a 30-second cooldown. The prefix command completion listener grants 1–20 EXP and 1 friendship EXP on a separate 10-second cooldown. Quests can also award EXP. A Potion of EXP grants 500 and a Jar of EXP grants 2,000. Level 2 starts at 100 EXP, level 5 at 600 and level 25 at 100,000. See [all level thresholds](domain/progression/rules.py). A grant that raises your level adds 15 current energy once, even if it skips several levels. Your regeneration cap grows by 15 per level.

**Friendship.** Give Veyra gold to earn 1 friendship EXP plus 1 per full 10G, or give items for 9 per unit. The daily limit is 50 friendship EXP across all sources. The allowance rolls over on the first gain of a new UTC day and lifetime EXP stays intact. Use `!helloVeyra` to check your title.

| EXP Required | Title |
|--------------|-------|
| 0 | Stranger |
| 100 | Acquaintance |
| 300 | Casual |
| 700 | Friend |
| 1,200 | Close Friend |
| 1,800 | Bestie |
| 2,500 | Veyra's favourite 💖 |

**Invites.** In the configured referral guild, Veyra compares invite use counts on a member join. Attribution requires a single known invite whose count increased and a valid registered inviter. A referred player qualifies when they first reach or pass level 5. The inviter receives every newly earned milestone automatically. `/invite` shows progress.

| Successful referrals | Reward |
|---:|---|
| 1 | 1 Iron Box |
| 3 | 300 chips |
| 7 | 1 Platinum Box |
| 11 | Veyra Early Supporter role |

Notifications follow committed progress. Closed DMs do not undo rewards. The role is delivered separately and retried if needed. Veyra reuses a unique matching role or creates one with no extra permissions. Duplicate names require administrator review.

## Games and events

### Guess the Number

Start with `!play`. Reply in the same channel within 30 seconds. Each of four stages draws a number from an inclusive range. The range sizes are 2, 4, 10 and 15. A wrong guess normally ends the game. Use `!use Hint Key` once during an active stage to turn the next miss into a higher or lower hint. Avoid using another key while a hint is pending. Completed games have a 12-hour cooldown.

| Exit stage | Reward |
|------------|--------|
| 1 | 1× Wooden Box |
| 2 | 1× Stone Box |
| 3 | 3× Stone Box |
| 4 | 1× Iron Box + 1× Wooden Box |
| Win (all 4) | 1× Platinum Box + 1× Stone Box |

### Wordle

`!solve_wordle` creates a thread and proposes guesses. Enter each suggestion in your puzzle, then send five feedback digits in the thread within 130 seconds. Use **0** for gray, **1** for yellow and **2** for green. Green, gray, yellow, gray, green becomes `20102`. For an existing game, supply up to five pairs to `/wordle_hint`, starting with `guess1` and `pattern1`. Both paths need the bundled [dictionary](wordle.txt).

### Animal races

`/start_race` opens a three-minute betting window with a 15-minute start cooldown per guild. Pick rabbit, turtle or fox, for example `!bet fox 20`. One entry per player costs at least 10 gold immediately. Animals move 1–4 tiles every four seconds until one reaches tile 30. Winners share 90% of the pool in proportion to their winning stakes. Individual payouts round down. The running race and entries are held in memory, so avoid restarting during a race.

### Casino

`/casino` shows five chip packs and five cashout options. The selection is cached in memory for the UTC date and can change on restart. Use the displayed pack IDs with `!buychips` and `!cashout`. See the [pack and bonus values](domain/casino/rules.py). Casino bets use chips. Payout multipliers include the stake, so a 2× payout on 10 chips is a net gain of 10.

| Game | Bet in chips | Payout on a win |
|---|---:|---|
| Flipcoin | 1–5,000 | 2× for the right side |
| Roulette | 10–2,500 | 10× for the right number |
| Slots | 10–2,000 | 1.6× for a pair, 4–25× for triples |
| Dungeon | 10–3,000 | Varies by area |

| Area | Death Chance | Multiplier |
|------|--------------|------------|
| Safe Caves | 20% | 1.20x |
| Goblin Tunnels | 35% | 1.50x |
| Ancient Ruins | 50% | 2.00x |
| Dragon Lair | 70% | 3.33x |
| Abyss Gate | 85% | 6.66x |

### Lottery and leaderboard

The scheduled lottery post has ticket buttons. Veyra and Lilith share a round and pot. **Tickets cost 10G on weekdays and 50G on weekends.** Each round keeps its starting price and closes at the next UTC midnight. One ticket is drawn uniformly from all entries and its owner wins the pot. Empty rounds pay nothing. Results are saved separately from delivery to each server.

`/leaderboard` shows the ten richest players. The weekly result uses a Sunday UTC identifier. A failed announcement can be retried from the saved ranking without increasing the winner's weekly-first count again.

## Developer reference

See the [README](README.md) for dependencies, startup and tests. See [database operations](deploy/backups.md) for the Linux backup timer, rclone configuration and restore drill.

### Discord configuration

- The application uses Pycord with the **Server Members** and **Message Content** intents. Keep the bot token private. Grant access to the channels and features in use, including embeds, history and Wordle threads.
- [Guild policy](domain/guild/guild_config.py) defines channel restrictions for Lilith and Selene. The original Veyra guild and the unknown-guild fallback have unrestricted channels. The configuration does not act as a server allowlist. Most commands use spam channels in restricted guilds. Commands marked with `non_spam_command` can use either allowed set.
- [Member joins](veyra.py) look for a text channel named `welcum`. [Introduction routing](utils/models/intromodel.py), [weekly standings](utils/embeds/leaderboard/weeklyleaderboard.py) and [lottery destinations](utils/embeds/lottery/sendlottery.py) each have separate channel settings. The animal race may mention the `Betters` role.
- [Referral tracking](services/refferal_services.py) needs permission to list guild invites. For [role rewards](services/referral_notifications.py), grant Manage Roles and place the bot role above the reward role. Check for duplicate names if delivery keeps retrying.
- [Application emojis](utils/emotes.py) belong to the configured Discord application. A test bot may lack production assets.

### Optional conversations

External conversation is disabled by default. Enabling `ENABLE_TALK_TO_VEYRA=true` requires `CONVO_MODEL_API_KEY`. Set `CONVO_MODEL_URL` to the intended service, which defaults to `http://127.0.0.1:8000/chat`. Check the channel ID in [on_message](veyra.py) before enabling. Eligible mentions or messages containing “veyra” in that channel can send player context and recent messages to the external service. With the flag off, Veyra skips conversation imports, startup and history fetching.

### Startup

1. [veyra.py](veyra.py) loads `veyra.env` and validates the token format, synchronous PostgreSQL URL and any required conversation key.
2. [Alembic startup](database/migrate.py) serializes revision checks. A pending upgrade on a nonempty database requires a verified local archive first. Backup or migration failure stops startup.
3. [Seed synchronization](database/seed.py) upserts [items and upgrade definitions](database/seed_data.py), including [gear shards](domain/battle/gear_shards.py), before services cache them. Edits to seeded definitions in the database can be overwritten. Make lasting catalogue changes in source.
4. All 14 extensions in `cogs_list` must load. A failure logs its traceback, prints the load count and exits before Discord login.
5. On ready, Veyra starts the scheduler if needed, synchronizes slash commands and caches invites. It attempts the opening lottery announcement when the scheduler starts. These operations log failures independently. Inspect the logs even when the bot appears online.

### Background jobs

[APScheduler registration](utils/jobs.py) uses UTC for calendar jobs.

| Schedule | Action |
|---|---|
| Startup and midnight | Prepare shop stock before buyback. Retry failed preparation in one minute. |
| Midnight | Open the new lottery round, process due draws and check existing loan reminders. Loan commands are disabled. |
| Startup and every minute | Check weekly standings and pending posts, lottery settlement and announcements, referral rewards and deliveries, and expired PvP wagers. |
| Every six minutes | Regenerate energy and send enabled full-energy notifications after commit. |
| Every 25 minutes | Reduce positive potion strain by one. |
| 03:00 UTC if installed | The independent [systemd timer](deploy/systemd/veyra-backup.timer) runs the daily backup even if the bot is offline. |

### Code and database map

| Change | Where to start |
|---|---|
| Commands and help | [Cogs](cogs/), [help UI](utils/embeds/help/helpembed.py), [command and topic data](utils/embeds/help/helpdata/), [scripted replies](responses/) |
| Items and economy | [Inventory rules](domain/inventory/rules.py), [item handlers](utils/usable_items.py), [wallet operations](services/economy_services.py), [jobs](services/jobs_services.py), [daily shop](services/shop_services.py), [marketplace](services/marketplace_services.py) |
| Crafting and progression | [Recipes](domain/alchemy/potion_recipes.py), [building descriptions](domain/buildings/building_descriptions.py), [quests](domain/quests/rules.py), [friendship](domain/friendship/rules.py) |
| Battles | [Content registry](services/battle/content_registry.py), [rounds](services/battle/round_resolution.py), [campaign](services/battle/campaign/campaign_config.py), [lesson](services/battle/tutorial_battle_services.py), [wagers](services/battle/wager_services.py) |
| Persistence | [Models](models/), [migrations](migrations/versions/), [session factory](database/sessionmaker.py), [integration tests](tests/integration/test_database_operations.py) |

For a schema change, update the mapped models, review a new Alembic revision against a disposable PostgreSQL database, then test a fresh installation and an upgrade. Run `alembic check` against the upgraded test database. Importing models alone does not apply migrations.
