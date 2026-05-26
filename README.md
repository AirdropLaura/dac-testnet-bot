# DAC L1 Testnet — Airdrop Automation Bot

Automates all tasks for the DAC L1 Testnet airdrop campaign.

## Quick Start

```bash
# 1. Install dependencies
pip install web3 requests python-dotenv

# 2. Copy and configure .env
cp .env.example .env
# Edit .env and add your private keys

# 3. Generate new wallets (optional)
python dac_automate.py --generate 3

# 4. Run all tasks
python dac_automate.py

# 5. Preview without executing
python dac_automate.py --dry-run
```

## What It Does

For each configured wallet, the script:

1. **Checks native DAC balance** — warns if below threshold
2. **Registers** at inception.dachain.io with referral `DAC287996`
3. **Claims Standard Early Badge** — API signature → on-chain `claimRank()`
4. **Completes social tasks** — Twitter, Discord, Telegram, etc.
5. **Claims DACC faucet** — backend API faucet endpoint
6. **Burns DAC for QE** — sends native DAC to `burnForQE()`
7. **Stakes QE** — stakes QE tokens in the pool
8. **Opens 5 quantum crates** — daily crate openings via API
9. **Claims staking fees** — if any pending rewards

## Network Details

| Setting       | Value                              |
|---------------|------------------------------------|
| RPC           | `https://rpctest.dachain.tech`     |
| Chain ID      | `21894` (0x5586)                   |
| Explorer      | `https://exptest.dachain.tech`     |
| Backend API   | `https://inception.dachain.io`     |

## Contract Addresses

| Contract     | Address                                      |
|--------------|----------------------------------------------|
| QE Exchange  | `0x3691A78bE270dB1f3b1a86177A8f23F89A8Cef24` |
| Rank Badge   | `0xB36ab4c2Bd6aCfC36e9D6c53F39F4301901Bd647` |

## Usage

```bash
# Run all tasks for all wallets
python dac_automate.py

# Dry-run mode (preview, no transactions)
python dac_automate.py --dry-run

# Cron mode — only recurring tasks (faucet + crates)
python dac_automate.py --cron

# Generate N new wallets and save to .env
python dac_automate.py --generate 5

# Use a specific private key
python dac_automate.py --wallet 0xabc123...

# Verbose debug output
python dac_automate.py -v

# Custom .env path
python dac_automate.py --env /path/to/.env
```

## Daily Cron Setup

For daily recurring tasks (faucet + crates):

```bash
# Edit crontab
crontab -e

# Run daily at 10:00 UTC
0 10 * * * cd /opt/dac-testnet-bot && /usr/bin/python3 dac_automate.py --cron >> cron.log 2>&1
```

## Configuration (.env)

| Variable               | Description                          | Default    |
|------------------------|--------------------------------------|------------|
| `WALLET_KEYS`          | Comma-separated private keys         | *(required)* |
| `REFERRAL_CODE`        | Referral code for registration       | `DAC287996` |
| `BURN_AMOUNT_WEI`      | DAC to burn for QE (wei)             | `10000000000000000` (0.01) |
| `STAKE_AMOUNT_WEI`     | QE to stake (empty = match burn)     | *(burn amount)* |
| `MIN_BALANCE_WEI`      | Min balance before warning           | `50000000000000000` (0.05) |
| `CRON_MODE`            | Enable cron mode                     | `false` |
| `LOG_FILE`             | Log file path                        | `/opt/dac-testnet-bot/dac_bot.log` |

## How It Works

### Badge Claiming Flow
```
Backend API (claim badge) → returns signature
    ↓
Contract: claimRank(rankId, signature) → mints badge NFT
```

### API Endpoint Discovery
The script tries multiple endpoint patterns for each API action:
- `POST /api/badge/claim` or `/api/claim-badge` or `/api/tasks/claim-badge`
- `POST /api/faucet/claim` or `/api/claim-faucet` or `/api/faucet`
- etc.

The first working endpoint is cached for subsequent calls.

## Logs

All activity is logged to `/opt/dac-testnet-bot/dac_bot.log` with timestamps.

## Security

- **Never commit `.env`** — add it to `.gitignore`
- Private keys are only stored in `.env` and loaded into memory
- Use dedicated testnet wallets, not your main wallets

## Troubleshooting

| Issue | Solution |
|-------|----------|
| "Cannot connect to RPC" | Check if https://rpctest.dachain.tech is up |
| "Badge tx reverted" | Badge may already be minted; check `hasMinted` |
| "Faucet on cooldown" | Wait for cooldown period to expire |
| "Insufficient balance" | Get testnet tokens from DAC faucet website |
| API 404 errors | Backend endpoints may have changed; run with `-v` to debug |

## License

For educational purposes only. Use at your own risk on testnets.
