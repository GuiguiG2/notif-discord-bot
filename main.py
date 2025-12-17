import discord
from discord.ext import commands, tasks
from datetime import datetime, timedelta, timezone
import os
from dotenv import load_dotenv

# =====================
# TOKEN
# =====================
load_dotenv()
TOKEN = os.getenv("DISCORD_TOKEN")
if not TOKEN:
    raise RuntimeError("DISCORD_TOKEN manquant")

intents = discord.Intents.all()
bot = commands.Bot(command_prefix="!", intents=intents)

# =====================
# CONFIG
# =====================
CONFIG = {
    "announce_channel": "annonces-partie",
    "ping_channel_name": "planning-inscription",

    "daily_days": 5,
    "daily_interval": 24,
    "mid_interval": 12,
    "urgent_interval": 3,

    "test_mode": False,
    "test_interval_minutes": 1
}

tracked_events = {}

# =====================
# ROLES (ON / OFF)
# =====================
ROLE_SETTINGS = {
    "Modo": True,
    "Président": True,
    "Vice-Président": True,
    "Secrétaire": True,
    "Trésorier": True,
    "Squad Leader": True,
    "Team Member": True,
    "Vétéran": True
}

# =====================
# READY
# =====================
@bot.event
async def on_ready():
    print(f"✅ Bot connecté : {bot.user}")
    reminder_loop.start()

# =====================
# BOUTONS UI
# =====================
class AttendanceView(discord.ui.View):
    def __init__(self, event_id):
        super().__init__(timeout=None)
        self.event_id = event_id

    async def record(self, interaction, value):
        tracked_events[self.event_id]["responses"][interaction.user.id] = value
        await interaction.response.send_message(
            f"Réponse enregistrée : {value}", ephemeral=True
        )

    @discord.ui.button(label="Présent", style=discord.ButtonStyle.success)
    async def present(self, interaction, button):
        await self.record(interaction, "✅")

    @discord.ui.button(label="Absent", style=discord.ButtonStyle.danger)
    async def absent(self, interaction, button):
        await self.record(interaction, "❌")

    @discord.ui.button(label="Incertain", style=discord.ButtonStyle.secondary)
    async def unsure(self, interaction, button):
        await self.record(interaction, "❓")

# =====================
# EVENT CALENDAR
# =====================
@bot.event
async def on_scheduled_event_create(event: discord.ScheduledEvent):
    guild = event.guild
    announce_channel = discord.utils.get(
        guild.text_channels, name=CONFIG["announce_channel"]
    )
    if not announce_channel:
        return

    embed = discord.Embed(
        title=event.name,
        description=event.description or "Aucune description",
        color=discord.Color.blue()
    )
    embed.add_field(
        name="🕒 Date",
        value=event.start_time.strftime("%d/%m/%Y %H:%M"),
        inline=False
    )
    embed.url = event.url
    if event.cover_image:
        embed.set_image(url=event.cover_image.url)

    msg = await announce_channel.send(embed=embed)
    thread = await msg.create_thread(
        name=f"🗓️ {event.name}",
        auto_archive_duration=1440
    )

    tracked_events[event.id] = {
        "event": event,
        "thread_id": thread.id,
        "responses": {},
        "last_reminder": None
    }

    await thread.send(
        "Merci d’indiquer votre présence :",
        view=AttendanceView(event.id)
    )

# =====================
# REMINDERS LOOP (1 MINUTE)
# =====================
@tasks.loop(seconds=30)
async def reminder_loop():
    now = datetime.now(timezone.utc)

    for data in tracked_events.values():
        event = data["event"]

        event_time = event.start_time
        if event_time.tzinfo is None:
            event_time = event_time.replace(tzinfo=timezone.utc)

        time_left = event_time - now
        if time_left.total_seconds() <= 0:
            continue

        guild = event.guild
        thread = guild.get_thread(data["thread_id"])
        ping_channel = discord.utils.get(
            guild.text_channels, name=CONFIG["ping_channel_name"]
        )
        if not thread or not ping_channel:
            continue

        non_responders = []
        for member in guild.members:
            if member.bot:
                continue
            if member.id in data["responses"]:
                continue
            if any(
                r.name.lower() in ROLE_SETTINGS
                and not ROLE_SETTINGS[r.name.lower()]
                for r in member.roles
            ):
                continue
            non_responders.append(member)

        if not non_responders:
            continue

        if CONFIG["test_mode"]:
            interval = timedelta(minutes=CONFIG["test_interval_minutes"])
        else:
            if time_left.days > CONFIG["daily_days"]:
                interval = timedelta(hours=CONFIG["daily_interval"])
            elif time_left.days > 3:
                interval = timedelta(hours=CONFIG["mid_interval"])
            else:
                interval = timedelta(hours=CONFIG["urgent_interval"])

        if data["last_reminder"] and now - data["last_reminder"] < interval:
            continue

        mentions = " ".join(m.mention for m in non_responders)

        await thread.send(f"🔔 {mentions}\nMerci de répondre.")
        await ping_channel.send(f"🔔 {mentions}\nRappel : **{event.name}**")

        for member in non_responders:
            try:
                await member.send(
                    f"🔔 Rappel : merci de répondre à l’événement **{event.name}**"
                )
            except:
                pass

        # RÉSUMÉ AUTOMATIQUE
        present = []
        absent = []
        unknown = []

        for member in guild.members:
            if member.bot:
                continue
            resp = data["responses"].get(member.id)
            if resp == "✅":
                present.append(member.display_name)
            elif resp == "❌":
                absent.append(member.display_name)
            else:
                unknown.append(member.display_name)

        await ping_channel.send(
            f"📊 **Résumé – {event.name}**\n"
            f"✅ Présents : {', '.join(present) or '—'}\n"
            f"❌ Absents : {', '.join(absent) or '—'}\n"
            f"⏳ Sans réponse : {', '.join(unknown) or '—'}"
        )

        data["last_reminder"] = now

# =====================
# COMMANDES DM
# =====================
@bot.command()
async def testmode(ctx, state):
    if ctx.guild:
        return
    CONFIG["test_mode"] = state.lower() == "on"
    await ctx.send(f"🧪 Mode test {'activé' if CONFIG['test_mode'] else 'désactivé'}")

@bot.command()
async def roles(ctx):
    if ctx.guild:
        return
    text = "\n".join(
        f"{r} : {'✅' if s else '❌'}" for r, s in ROLE_SETTINGS.items()
    )
    await ctx.send(f"🎭 Rôles :\n```{text}```")

@bot.command()
async def role(ctx, name, state):
    if ctx.guild:
        return
    name = name.lower()
    if name not in ROLE_SETTINGS:
        await ctx.send("❌ Rôle inconnu")
        return
    ROLE_SETTINGS[name] = state.lower() == "on"
    await ctx.send(f"{name} → {'activé' if ROLE_SETTINGS[name] else 'désactivé'}")

# =====================
# RUN
# =====================
bot.run(TOKEN)
