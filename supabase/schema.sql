-- Farm Life: everything the server needs in Supabase.
-- Paste this into the SQL Editor of your Supabase project and run it once. Running it again is safe.
--
-- Money is kept in cents, weight in grams. Only the server (secret key) can touch these tables:
-- row level security is on and there are no policies, so the publishable key can read nothing.

create table if not exists public.profiles (
	id uuid primary key references auth.users (id) on delete cascade,
	name text not null,
	money bigint not null default 0 check (money >= 0),
	look jsonb not null default '{}',
	worlds_created int not null default 0,
	current_world uuid,
	created_at timestamptz not null default now()
);

create table if not exists public.worlds (
	id uuid primary key default gen_random_uuid(),
	name text not null,
	owner_id uuid not null references public.profiles (id) on delete cascade,
	seed bigint not null,                    -- the island is grown from this number
	market_x int not null,                   -- where the trading post stands
	market_z int not null,
	invite_code text not null unique,
	is_open boolean not null default false,  -- open worlds are listed for everybody
	state jsonb not null default '{}',       -- what players changed: open doors and so on
	created_at timestamptz not null default now()
);
create index if not exists worlds_owner on public.worlds (owner_id);
create index if not exists worlds_open on public.worlds (created_at desc) where is_open;

create table if not exists public.world_members (
	world_id uuid not null references public.worlds (id) on delete cascade,
	player_id uuid not null references public.profiles (id) on delete cascade,
	place jsonb,                             -- [x, y, z, turn] where the player left
	banned boolean not null default false,
	joined_at timestamptz not null default now(),
	last_seen timestamptz not null default now(),
	primary key (world_id, player_id)
);
create index if not exists members_player on public.world_members (player_id);

alter table public.profiles drop constraint if exists profiles_current_world_fkey;
alter table public.profiles add constraint profiles_current_world_fkey
	foreign key (current_world) references public.worlds (id) on delete set null;

-- The inventory. kind 'fish': one row per catch. kind 'wear': clothes, bags and tools, owned once.
create table if not exists public.items (
	id bigint generated always as identity primary key,
	player_id uuid not null references public.profiles (id) on delete cascade,
	kind text not null check (kind in ('fish', 'wear')),
	item text not null,
	grams int not null default 0,
	value bigint not null default 0,         -- what the trader pays, in cents
	created_at timestamptz not null default now()
);
create index if not exists items_player on public.items (player_id);
create unique index if not exists items_wear_once on public.items (player_id, item) where kind = 'wear';

-- One row per advert watched to get a better price.
create table if not exists public.ad_tickets (
	id uuid primary key default gen_random_uuid(),
	player_id uuid not null references public.profiles (id) on delete cascade,
	status text not null default 'waiting' check (status in ('waiting', 'earned', 'used')),
	transaction_id text unique,
	created_at timestamptz not null default now(),
	used_at timestamptz
);
create index if not exists ad_tickets_player on public.ad_tickets (player_id, created_at);

alter table public.profiles enable row level security;
alter table public.worlds enable row level security;
alter table public.world_members enable row level security;
alter table public.items enable row level security;
alter table public.ad_tickets enable row level security;

-- ---- game rules -------------------------------------------------------------------------------
-- Each one locks the player's row first, so two requests at once cannot spend the same money.
-- raise exception 'word' becomes the error code the game shows a message for.

create or replace function public.catch_fish(p_player uuid, p_item text, p_grams int, p_value bigint, p_room int, p_every int)
returns public.items language plpgsql set search_path = '' as $$
declare made public.items;
begin
	perform 1 from public.profiles where id = p_player for update;
	if (select count(*) from public.items where player_id = p_player and kind = 'fish') >= p_room then
		raise exception 'bag_full';
	end if;
	if exists (select 1 from public.items where player_id = p_player and kind = 'fish'
		and created_at > clock_timestamp() - make_interval(secs => p_every)) then
		raise exception 'too_fast';
	end if;
	insert into public.items (player_id, kind, item, grams, value, created_at)
		values (p_player, 'fish', p_item, p_grams, p_value, clock_timestamp()) returning * into made;
	return made;
end $$;

-- Sells every fish. With an earned advert ticket the trader pays p_bonus percent.
create or replace function public.sell_goods(p_player uuid, p_ticket uuid, p_bonus int)
returns jsonb language plpgsql set search_path = '' as $$
declare total bigint; now_money bigint;
begin
	perform 1 from public.profiles where id = p_player for update;
	select coalesce(sum(value), 0) into total from public.items where player_id = p_player and kind = 'fish';
	if total = 0 then
		raise exception 'nothing_to_sell';
	end if;
	if p_ticket is not null then
		update public.ad_tickets set status = 'used', used_at = now()
			where id = p_ticket and player_id = p_player and status = 'earned';
		if not found then
			raise exception 'ad_not_finished';
		end if;
		total := total * p_bonus / 100;
	end if;
	delete from public.items where player_id = p_player and kind = 'fish';
	update public.profiles set money = money + total where id = p_player returning money into now_money;
	return jsonb_build_object('earned', total, 'money', now_money);
end $$;

create or replace function public.buy_item(p_player uuid, p_item text, p_price bigint)
returns bigint language plpgsql set search_path = '' as $$
declare now_money bigint;
begin
	select money into now_money from public.profiles where id = p_player for update;
	if exists (select 1 from public.items where player_id = p_player and kind = 'wear' and item = p_item) then
		raise exception 'already_owned';
	end if;
	if now_money < p_price then
		raise exception 'not_enough_money';
	end if;
	insert into public.items (player_id, kind, item) values (p_player, 'wear', p_item);
	update public.profiles set money = money - p_price where id = p_player returning money into now_money;
	return now_money;
end $$;

-- The first world is free, every one after that costs p_price.
create or replace function public.create_world(p_player uuid, p_name text, p_open boolean, p_seed bigint,
	p_market_x int, p_market_z int, p_code text, p_price bigint)
returns public.worlds language plpgsql set search_path = '' as $$
declare who public.profiles; made public.worlds; cost bigint;
begin
	select * into who from public.profiles where id = p_player for update;
	cost := case when who.worlds_created = 0 then 0 else p_price end;
	if who.money < cost then
		raise exception 'not_enough_money';
	end if;
	insert into public.worlds (name, owner_id, seed, market_x, market_z, invite_code, is_open)
		values (p_name, p_player, p_seed, p_market_x, p_market_z, p_code, p_open) returning * into made;
	insert into public.world_members (world_id, player_id) values (made.id, p_player);
	update public.profiles set money = money - cost, worlds_created = worlds_created + 1, current_world = made.id
		where id = p_player;
	return made;
end $$;

-- An advert was watched to the end. Google may call more than once, so repeats do nothing.
create or replace function public.earn_ticket(p_ticket uuid, p_transaction text)
returns boolean language plpgsql set search_path = '' as $$
begin
	update public.ad_tickets set status = 'earned', transaction_id = p_transaction
		where id = p_ticket and status = 'waiting' and created_at > now() - interval '1 hour';
	return found;
exception when unique_violation then
	return false;
end $$;

create or replace function public.start_ad(p_player uuid, p_limit int)
returns uuid language plpgsql set search_path = '' as $$
declare made uuid;
begin
	perform 1 from public.profiles where id = p_player for update;
	if (select count(*) from public.ad_tickets where player_id = p_player and status = 'used'
		and used_at > now() - interval '24 hours') >= p_limit then
		raise exception 'ad_limit';
	end if;
	delete from public.ad_tickets where player_id = p_player and status = 'waiting' and created_at < now() - interval '1 day';
	insert into public.ad_tickets (player_id) values (p_player) returning id into made;
	return made;
end $$;

-- Changes one thing in a world without overwriting what others changed at the same moment.
create or replace function public.set_world_state(p_world uuid, p_change jsonb)
returns void language sql set search_path = '' as $$
	update public.worlds set state = state || p_change where id = p_world;
$$;

revoke all on public.profiles, public.worlds, public.world_members, public.items, public.ad_tickets from anon, authenticated;
grant all on public.profiles, public.worlds, public.world_members, public.items, public.ad_tickets to service_role;
do $$
declare f text;
begin
	for f in select p.oid::regprocedure::text from pg_catalog.pg_proc p
		where p.pronamespace = 'public'::regnamespace
		and p.proname in ('catch_fish', 'sell_goods', 'buy_item', 'create_world', 'earn_ticket', 'start_ad', 'set_world_state') loop
		execute format('revoke all on function %s from public, anon, authenticated', f);
		execute format('grant execute on function %s to service_role', f);
	end loop;
end $$;
