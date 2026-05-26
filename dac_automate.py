#!/usr/bin/env python3
"""
DAC L1 Testnet Airdrop Automation Bot
======================================
Automates all tasks for the DAC testnet airdrop campaign:
- Wallet generation/import
- Badge claiming (API signature + on-chain)
- Social task completion
- DACC faucet claiming
- QE token burning & staking
- Quantum crate opening (5 daily)

Usage:
    python dac_automate.py                  # Run all tasks
    python dac_automate.py --cron           # Daily recurring only (faucet + crates)
    python dac_automate.py --dry-run        # Preview without executing
    python dac_automate.py --generate N     # Generate N new wallets and save to .env
"""

import os
import sys
import json
import time
import logging
import argparse
import datetime
from pathlib import Path
from typing import Optional, Dict, Any, List, Tuple

try:
    from web3 import Web3
    from eth_account import Account
    # web3 v7+ uses ExtraDataToPOAMiddleware
    try:
        from web3.middleware import ExtraDataToPOAMiddleware as POAMiddleware
    except ImportError:
        # web3 v6 fallback
        from web3.middleware import geth_poa_middleware as POAMiddleware
except ImportError:
    print("ERROR: web3 not installed. Run: pip install web3")
    sys.exit(1)

try:
    import requests
except ImportError:
    print("ERROR: requests not installed. Run: pip install requests")
    sys.exit(1)

try:
    from dotenv import load_dotenv
except ImportError:
    print("ERROR: python-dotenv not installed. Run: pip install python-dotenv")
    sys.exit(1)


# ─── Terminal Colors ─────────────────────────────────────────────────────────

class C:
    """ANSI color codes for terminal output."""
    RESET   = "\033[0m"
    BOLD    = "\033[1m"
    DIM     = "\033[2m"
    RED     = "\033[91m"
    GREEN   = "\033[92m"
    YELLOW  = "\033[93m"
    BLUE    = "\033[94m"
    MAGENTA = "\033[95m"
    CYAN    = "\033[96m"
    WHITE   = "\033[97m"
    BG_GREEN = "\033[42m"
    BG_RED   = "\033[41m"
    BG_YELLOW = "\033[43m"


def banner():
    print(f"""
{C.CYAN}{C.BOLD}╔══════════════════════════════════════════════════════╗
║         DAC L1 Testnet — Airdrop Automation          ║
║                   v1.0.0  •  2025                     ║
╚══════════════════════════════════════════════════════╝{C.RESET}
""")


def log_info(msg):    print(f"  {C.GREEN}✔{C.RESET} {msg}")
def log_warn(msg):    print(f"  {C.YELLOW}⚠{C.RESET} {msg}")
def log_error(msg):   print(f"  {C.RED}✘{C.RESET} {msg}")
def log_step(msg):    print(f"\n{C.CYAN}{C.BOLD}▸ {msg}{C.RESET}")
def log_dim(msg):     print(f"  {C.DIM}{msg}{C.RESET}")
def log_wallet(addr, idx=None):
    prefix = f"Wallet #{idx+1} " if idx is not None else ""
    print(f"\n{C.MAGENTA}{C.BOLD}{'═'*56}")
    print(f"  {prefix}[ {addr[:6]}...{addr[-4:]} ]")
    print(f"{'═'*56}{C.RESET}")


# ─── ABI Definitions ─────────────────────────────────────────────────────────

QE_EXCHANGE_ABI = json.loads("""[
    {
        "inputs": [],
        "name": "burnForQE",
        "outputs": [],
        "stateMutability": "payable",
        "type": "function"
    },
    {
        "inputs": [
            {"internalType": "uint256", "name": "amount", "type": "uint256"}
        ],
        "name": "stake",
        "outputs": [],
        "stateMutability": "payable",
        "type": "function"
    },
    {
        "inputs": [
            {"internalType": "uint256", "name": "amount", "type": "uint256"}
        ],
        "name": "unstake",
        "outputs": [],
        "stateMutability": "nonpayable",
        "type": "function"
    },
    {
        "inputs": [],
        "name": "claimFees",
        "outputs": [],
        "stateMutability": "nonpayable",
        "type": "function"
    },
    {
        "inputs": [
            {"internalType": "address", "name": "account", "type": "address"}
        ],
        "name": "pendingFees",
        "outputs": [
            {"internalType": "uint256", "name": "", "type": "uint256"}
        ],
        "stateMutability": "view",
        "type": "function"
    }
]""")

RANK_BADGE_ABI = json.loads("""[
    {
        "inputs": [
            {"internalType": "uint8", "name": "rankId", "type": "uint8"},
            {"internalType": "bytes", "name": "signature", "type": "bytes"}
        ],
        "name": "claimRank",
        "outputs": [],
        "stateMutability": "nonpayable",
        "type": "function"
    },
    {
        "inputs": [
            {"internalType": "address", "name": "", "type": "address"}
        ],
        "name": "hasMinted",
        "outputs": [
            {"internalType": "bool", "name": "", "type": "bool"}
        ],
        "stateMutability": "view",
        "type": "function"
    }
]""")

# ERC-20 minimal ABI for QE token balance/approval
ERC20_ABI = json.loads("""[
    {
        "inputs": [{"internalType": "address", "name": "account", "type": "address"}],
        "name": "balanceOf",
        "outputs": [{"internalType": "uint256", "name": "", "type": "uint256"}],
        "stateMutability": "view",
        "type": "function"
    },
    {
        "inputs": [],
        "name": "decimals",
        "outputs": [{"internalType": "uint8", "name": "", "type": "uint8"}],
        "stateMutability": "view",
        "type": "function"
    },
    {
        "inputs": [],
        "name": "symbol",
        "outputs": [{"internalType": "string", "name": "", "type": "string"}],
        "stateMutability": "view",
        "type": "function"
    }
]""")


# ─── Configuration ───────────────────────────────────────────────────────────

class Config:
    """Load configuration from .env file."""
    def __init__(self, env_path: str = None):
        if env_path:
            load_dotenv(env_path)
        else:
            # Try loading from script directory and CWD
            script_dir = Path(__file__).parent
            for candidate in [script_dir / ".env", Path.cwd() / ".env"]:
                if candidate.exists():
                    load_dotenv(candidate)
                    break

        self.wallet_keys: List[str] = self._parse_keys(os.getenv("WALLET_KEYS", ""))
        self.referral_code: str = os.getenv("REFERRAL_CODE", "DAC287996")
        self.burn_amount: int = int(os.getenv("BURN_AMOUNT_WEI", "10000000000000000"))
        self.stake_amount: Optional[int] = self._parse_int(os.getenv("STAKE_AMOUNT_WEI", ""))
        self.rpc_url: str = os.getenv("RPC_URL", "https://rpctest.dachain.tech")
        self.chain_id: int = int(os.getenv("CHAIN_ID", "21894"))
        self.explorer_api: str = os.getenv("EXPLORER_API", "https://exptest.dachain.tech")
        self.backend_api: str = os.getenv("BACKEND_API", "https://inception.dachain.io")
        self.qe_contract: str = os.getenv("QE_EXCHANGE_CONTRACT", "0x3691A78bE270dB1f3b1a86177A8f23F89A8Cef24")
        self.badge_contract: str = os.getenv("RANK_BADGE_CONTRACT", "0xB36ab4c2Bd6aCfC36e9D6c53F39F4301901Bd647")
        self.min_balance: int = int(os.getenv("MIN_BALANCE_WEI", "50000000000000000"))
        self.log_file: str = os.getenv("LOG_FILE", "/opt/dac-testnet-bot/dac_bot.log")
        self.cron_mode: bool = os.getenv("CRON_MODE", "false").lower() in ("true", "1", "yes")

    @staticmethod
    def _parse_keys(raw: str) -> List[str]:
        if not raw.strip():
            return []
        return [k.strip() for k in raw.split(",") if k.strip()]

    @staticmethod
    def _parse_int(raw: str) -> Optional[int]:
        try:
            return int(raw) if raw.strip() else None
        except ValueError:
            return None


# ─── Logger ───────────────────────────────────────────────────────────────────

def setup_logging(log_file: str) -> logging.Logger:
    logger = logging.getLogger("dac_bot")
    logger.setLevel(logging.DEBUG)

    # File handler
    fh = logging.FileHandler(log_file)
    fh.setLevel(logging.DEBUG)
    fh.setFormatter(logging.Formatter(
        "%(asctime)s [%(levelname)s] %(message)s", datefmt="%Y-%m-%d %H:%M:%S"
    ))
    logger.addHandler(fh)
    return logger


# ─── API Client ───────────────────────────────────────────────────────────────

class DACBackendAPI:
    """Client for the DAC inception backend API."""

    # Known endpoint patterns — try these in order (from frontend reverse engineering)
    ENDPOINTS = {
        "register":    ["/api/auth/wallet/", "/api/inception/sync/"],
        "login":       ["/api/auth/wallet/", "/api/inception/profile/"],
        "badge":       ["/api/inception/claim-badge/", "/api/inception/nft/claim-signature/"],
        "flash_badge": ["/api/inception/flash-badge/claim/"],
        "task":        ["/api/inception/task/"],
        "faucet":      ["/api/inception/faucet/", "/api/inception/faucet/queue/"],
        "crate":       ["/api/inception/crate/open/"],
        "tasks_list":  ["/api/inception/task/"],
        "profile":     ["/api/inception/profile/"],
        "config":      ["/api/inception/config/"],
        "badges":      ["/api/inception/badges/catalog/"],
        "sync":        ["/api/inception/sync/"],
        "confirm_burn": ["/api/inception/exchange/confirm-burn/"],
        "confirm_stake": ["/api/inception/exchange/confirm-stake/"],
        "network":     ["/api/inception/network/"],
    }

    def __init__(self, base_url: str, logger: logging.Logger):
        self.base = base_url.rstrip("/")
        self.logger = logger
        self.session = requests.Session()
        self.session.headers.update({
            "Content-Type": "application/json",
            "Accept": "application/json",
            "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/120.0.0.0 Safari/537.36",
            "Origin": "https://inception.dachain.io",
            "Referer": "https://inception.dachain.io/",
        })
        self._endpoint_cache: Dict[str, str] = {}

    def _try_endpoints(self, action: str, method: str = "POST", **kwargs) -> Optional[requests.Response]:
        """Try multiple endpoint patterns, cache the first that works."""
        if action in self._endpoint_cache:
            path = self._endpoint_cache[action]
            url = f"{self.base}{path}"
            try:
                resp = self.session.request(method, url, timeout=30, **kwargs)
                if resp.status_code != 404:
                    return resp
            except requests.RequestException:
                pass

        patterns = self.ENDPOINTS.get(action, [f"/api/{action}"])
        for path in patterns:
            url = f"{self.base}{path}"
            try:
                self.logger.debug(f"Trying {method} {url}")
                resp = self.session.request(method, url, timeout=30, **kwargs)
                if resp.status_code not in (404, 405):
                    self._endpoint_cache[action] = path
                    self.logger.debug(f"  → {resp.status_code}: {resp.text[:200]}")
                    return resp
            except requests.RequestException as e:
                self.logger.debug(f"  → Error: {e}")
                continue
        return None

    def set_auth_token(self, token: str):
        """Set JWT auth token for subsequent requests."""
        self.session.headers["Authorization"] = f"Bearer {token}"

    def register(self, address: str, referral: str) -> Dict[str, Any]:
        """Register a new account with referral code."""
        payload = {
            "walletAddress": address,
            "address": address,
            "referralCode": referral,
            "referral": referral,
        }
        resp = self._try_endpoints("register", json=payload)
        if resp and resp.status_code in (200, 201):
            data = resp.json()
            # Extract token if provided
            token = data.get("token") or data.get("accessToken") or data.get("data", {}).get("token")
            if token:
                self.set_auth_token(token)
            return {"success": True, "data": data}
        elif resp:
            # Might already be registered
            try:
                data = resp.json()
                if "already" in str(data).lower() or "exist" in str(data).lower():
                    return {"success": True, "data": data, "already_registered": True}
                return {"success": False, "data": data, "status": resp.status_code}
            except Exception:
                return {"success": False, "text": resp.text[:500], "status": resp.status_code}
        return {"success": False, "error": "No reachable endpoint"}

    def login(self, address: str, message: str = "", signature: str = "") -> Dict[str, Any]:
        """Login with wallet signature or address."""
        payload = {
            "walletAddress": address,
            "address": address,
            "message": message or f"Sign in to DAC at {int(time.time())}",
            "signature": signature,
        }
        resp = self._try_endpoints("login", json=payload)
        if resp and resp.status_code == 200:
            data = resp.json()
            token = data.get("token") or data.get("accessToken") or data.get("data", {}).get("token")
            if token:
                self.set_auth_token(token)
            return {"success": True, "data": data}
        return {"success": False, "status": resp.status_code if resp else None}

    def claim_badge(self, address: str, rank_id: int = 1) -> Dict[str, Any]:
        """Claim badge via API to get signature for on-chain call."""
        payload = {
            "walletAddress": address,
            "address": address,
            "rankId": rank_id,
            "rank_id": rank_id,
        }
        resp = self._try_endpoints("badge", json=payload)
        if resp and resp.status_code == 200:
            data = resp.json()
            # Extract signature from various possible response shapes
            sig = (
                data.get("signature") or
                data.get("data", {}).get("signature") or
                data.get("data", {}).get("sig")
            )
            return {"success": True, "signature": sig, "data": data}
        return {
            "success": False,
            "status": resp.status_code if resp else None,
            "data": resp.json() if resp else None
        }

    def claim_flash_badge(self, address: str) -> Dict[str, Any]:
        """Claim flash badge."""
        payload = {"walletAddress": address, "address": address}
        resp = self._try_endpoints("flash_badge", json=payload)
        if resp and resp.status_code == 200:
            return {"success": True, "data": resp.json()}
        return {"success": False, "status": resp.status_code if resp else None}

    def complete_task(self, address: str, task_id: str = None) -> Dict[str, Any]:
        """Complete a social task."""
        payload = {
            "walletAddress": address,
            "address": address,
        }
        if task_id:
            payload["taskId"] = task_id
            payload["task_id"] = task_id
        resp = self._try_endpoints("task", json=payload)
        if resp and resp.status_code == 200:
            return {"success": True, "data": resp.json()}
        return {"success": False, "status": resp.status_code if resp else None}

    def get_tasks(self, address: str) -> Dict[str, Any]:
        """Get list of available tasks."""
        resp = self._try_endpoints("tasks_list", method="GET",
                                   params={"walletAddress": address, "address": address})
        if resp and resp.status_code == 200:
            return {"success": True, "data": resp.json()}
        return {"success": False, "status": resp.status_code if resp else None}

    def claim_faucet(self, address: str) -> Dict[str, Any]:
        """Claim DACC faucet tokens."""
        payload = {
            "walletAddress": address,
            "address": address,
        }
        resp = self._try_endpoints("faucet", json=payload)
        if resp and resp.status_code == 200:
            return {"success": True, "data": resp.json()}
        return {
            "success": False,
            "status": resp.status_code if resp else None,
            "data": resp.json() if resp and resp.headers.get("content-type", "").startswith("application/json") else None,
            "text": resp.text[:300] if resp else None
        }

    def open_crate(self, address: str) -> Dict[str, Any]:
        """Open a quantum crate."""
        payload = {
            "walletAddress": address,
            "address": address,
        }
        resp = self._try_endpoints("crate", json=payload)
        if resp and resp.status_code == 200:
            return {"success": True, "data": resp.json()}
        return {
            "success": False,
            "status": resp.status_code if resp else None,
            "data": resp.json() if resp and resp.headers.get("content-type", "").startswith("application/json") else None,
            "text": resp.text[:300] if resp else None
        }


# ─── Blockchain Client ───────────────────────────────────────────────────────

class DACChain:
    """Client for DAC L1 testnet on-chain interactions."""

    def __init__(self, config: Config, logger: logging.Logger):
        self.config = config
        self.logger = logger
        self.w3 = Web3(Web3.HTTPProvider(config.rpc_url))

        # Inject PoA middleware for testnet compatibility
        try:
            self.w3.middleware_onion.inject(POAMiddleware, layer=0)
        except Exception:
            pass

        if not self.w3.is_connected():
            raise ConnectionError(f"Cannot connect to RPC: {config.rpc_url}")

        self.qe_contract = self.w3.eth.contract(
            address=Web3.to_checksum_address(config.qe_contract),
            abi=QE_EXCHANGE_ABI
        )
        self.badge_contract = self.w3.eth.contract(
            address=Web3.to_checksum_address(config.badge_contract),
            abi=RANK_BADGE_ABI
        )
        self.logger.info(f"Connected to DAC chain ID {config.chain_id}")

    def get_balance(self, address: str) -> int:
        """Get native DAC balance in wei."""
        return self.w3.eth.get_balance(Web3.to_checksum_address(address))

    def get_nonce(self, address: str) -> int:
        return self.w3.eth.get_transaction_count(Web3.to_checksum_address(address))

    def sign_and_send(self, tx: dict, private_key: str) -> str:
        """Sign and send a transaction, return tx hash."""
        signed = self.w3.eth.account.sign_transaction(tx, private_key)
        tx_hash = self.w3.eth.send_raw_transaction(signed.raw_transaction)
        return tx_hash.hex()

    def wait_for_receipt(self, tx_hash: str, timeout: int = 120) -> dict:
        """Wait for transaction receipt."""
        return self.w3.eth.wait_for_transaction_receipt(tx_hash, timeout=timeout)

    def build_and_send(self, fn, private_key: str, from_addr: str, value: int = 0) -> Tuple[str, dict]:
        """Build, sign, send, and wait for a contract transaction."""
        tx = fn.build_transaction({
            "from": Web3.to_checksum_address(from_addr),
            "nonce": self.get_nonce(from_addr),
            "gas": 500000,
            "gasPrice": self.w3.eth.gas_price,
            "chainId": self.config.chain_id,
            "value": value,
        })
        tx_hash = self.sign_and_send(tx, private_key)
        receipt = self.wait_for_receipt(tx_hash)
        return tx_hash, receipt

    def check_badge_minted(self, address: str) -> bool:
        """Check if address already has a badge."""
        return self.badge_contract.functions.hasMinted(
            Web3.to_checksum_address(address)
        ).call()

    def claim_rank_onchain(self, rank_id: int, signature: str, private_key: str, address: str) -> Tuple[str, dict]:
        """Claim rank badge on-chain using server signature."""
        # Ensure signature is bytes
        if isinstance(signature, str) and signature.startswith("0x"):
            sig_bytes = bytes.fromhex(signature[2:])
        elif isinstance(signature, str):
            sig_bytes = bytes.fromhex(signature)
        else:
            sig_bytes = signature

        fn = self.badge_contract.functions.claimRank(rank_id, sig_bytes)
        return self.build_and_send(fn, private_key, address)

    def burn_for_qe(self, amount_wei: int, private_key: str, address: str) -> Tuple[str, dict]:
        """Burn native DAC for QE tokens."""
        fn = self.qe_contract.functions.burnForQE()
        return self.build_and_send(fn, private_key, address, value=amount_wei)

    def stake_qe(self, amount_wei: int, private_key: str, address: str) -> Tuple[str, dict]:
        """Stake QE tokens in pool."""
        fn = self.qe_contract.functions.stake(amount_wei)
        return self.build_and_send(fn, private_key, address)

    def check_pending_fees(self, address: str) -> int:
        """Check pending staking fees."""
        return self.qe_contract.functions.pendingFees(
            Web3.to_checksum_address(address)
        ).call()

    def claim_fees(self, private_key: str, address: str) -> Tuple[str, dict]:
        """Claim staking fees."""
        fn = self.qe_contract.functions.claimFees()
        return self.build_and_send(fn, private_key, address)


# ─── Wallet Manager ───────────────────────────────────────────────────────────

class WalletManager:
    """Manage wallets for batch operations."""

    def __init__(self, config: Config, logger: logging.Logger):
        self.config = config
        self.logger = logger
        self.wallets: List[Dict[str, str]] = []

    def load_wallets(self) -> List[Dict[str, str]]:
        """Load wallets from config keys."""
        self.wallets = []
        for key in self.config.wallet_keys:
            if not key.startswith("0x"):
                key = "0x" + key
            try:
                acct = Account.from_key(key)
                self.wallets.append({
                    "address": acct.address,
                    "private_key": key,
                })
            except Exception as e:
                self.logger.error(f"Invalid private key: {key[:10]}... — {e}")
        return self.wallets

    def generate_wallets(self, count: int) -> List[Dict[str, str]]:
        """Generate new wallets."""
        new_wallets = []
        for _ in range(count):
            acct = Account.create()
            new_wallets.append({
                "address": acct.address,
                "private_key": acct.key.hex(),
            })
            self.wallets.append({
                "address": acct.address,
                "private_key": acct.key.hex(),
            })
        return new_wallets

    def save_wallets_to_env(self, env_path: str = None):
        """Append wallet keys to .env file."""
        if not env_path:
            env_path = str(Path(__file__).parent / ".env")

        keys_str = ",".join(w["private_key"] for w in self.wallets)

        env_path_obj = Path(env_path)
        if env_path_obj.exists():
            content = env_path_obj.read_text()
            if "WALLET_KEYS=" in content:
                # Replace existing WALLET_KEYS line
                lines = content.split("\n")
                new_lines = []
                for line in lines:
                    if line.strip().startswith("WALLET_KEYS="):
                        new_lines.append(f"WALLET_KEYS={keys_str}")
                    else:
                        new_lines.append(line)
                content = "\n".join(new_lines)
            else:
                content += f"\nWALLET_KEYS={keys_str}\n"
            env_path_obj.write_text(content)
        else:
            env_path_obj.write_text(f"WALLET_KEYS={keys_str}\n")

        self.logger.info(f"Saved {len(self.wallets)} wallet keys to {env_path}")


# ─── Task Runner ──────────────────────────────────────────────────────────────

class DACTaskRunner:
    """Execute all airdrop tasks for a single wallet."""

    def __init__(self, wallet: Dict[str, str], chain: DACChain, api: DACBackendAPI,
                 config: Config, logger: logging.Logger, dry_run: bool = False):
        self.wallet = wallet
        self.address = wallet["address"]
        self.private_key = wallet["private_key"]
        self.chain = chain
        self.api = api
        self.config = config
        self.logger = logger
        self.dry_run = dry_run

        # Track results
        self.results = {
            "balance_ok": False,
            "faucet_claimed": False,
            "registered": False,
            "badge_claimed": False,
            "tasks_completed": 0,
            "dacc_faucet_claimed": False,
            "burn_success": False,
            "stake_success": False,
            "crates_opened": 0,
            "fees_claimed": False,
            "errors": [],
        }

    def run_all(self) -> Dict[str, Any]:
        """Execute the full task pipeline."""
        log_wallet(self.address)
        self.logger.info(f"Processing wallet {self.address}")

        self._step_check_balance()
        self._step_register()
        self._step_claim_badge()
        self._step_social_tasks()
        self._step_claim_dacc_faucet()
        self._step_burn_for_qe()
        self._step_stake_qe()
        self._step_open_crates()
        self._step_claim_fees()

        return self.results

    def run_cron(self) -> Dict[str, Any]:
        """Execute recurring daily tasks only."""
        log_wallet(self.address)
        self.logger.info(f"Cron mode for wallet {self.address}")

        self._step_check_balance()
        self._step_claim_dacc_faucet()
        self._step_open_crates()

        return self.results

    def _tx_tag(self, tx_hash: str) -> str:
        """Format tx hash as explorer link."""
        return f"tx: {tx_hash[:10]}...{tx_hash[-6:]}"

    # ── Step Implementations ──

    def _step_check_balance(self):
        log_step("Checking native DAC balance")
        try:
            balance = self.chain.get_balance(self.address)
            balance_eth = self.chain.w3.from_wei(balance, "ether")
            log_info(f"Balance: {balance_eth:.6f} DAC ({balance} wei)")
            self.logger.info(f"Balance: {balance} wei")

            if balance < self.config.min_balance:
                log_warn(f"Balance below minimum ({self.chain.w3.from_wei(self.config.min_balance, 'ether')} DAC)")
                log_info("You may need to get testnet tokens from the DAC faucet website")
            else:
                self.results["balance_ok"] = True
        except Exception as e:
            log_error(f"Balance check failed: {e}")
            self.results["errors"].append(f"balance: {e}")

    def _step_register(self):
        log_step("Registering with referral")
        try:
            if self.dry_run:
                log_info("[DRY RUN] Would register with referral " + self.config.referral_code)
                return

            result = self.api.register(self.address, self.config.referral_code)
            if result.get("success"):
                if result.get("already_registered"):
                    log_info("Already registered — skipping")
                else:
                    log_info("Registered successfully")
                self.results["registered"] = True
            else:
                log_warn(f"Registration: {result}")
                self.results["errors"].append(f"register: {result}")
        except Exception as e:
            log_error(f"Registration failed: {e}")
            self.results["errors"].append(f"register: {e}")

    def _step_claim_badge(self):
        log_step("Claiming Standard Early Badge")

        # First check if already minted on-chain
        try:
            already_minted = self.chain.check_badge_minted(self.address)
            if already_minted:
                log_info("Badge already minted on-chain — skipping")
                self.results["badge_claimed"] = True
                return
        except Exception as e:
            self.logger.debug(f"hasMinted check error: {e}")

        try:
            if self.dry_run:
                log_info("[DRY RUN] Would claim badge (API + on-chain)")
                return

            # Step 1: Get signature from API
            log_dim("Requesting signature from backend API...")
            api_result = self.api.claim_badge(self.address, rank_id=1)

            if not api_result.get("success"):
                log_warn(f"Badge API call failed: {api_result}")
                self.results["errors"].append(f"badge_api: {api_result}")
                return

            signature = api_result.get("signature")
            if not signature:
                log_warn(f"No signature in response: {api_result.get('data', {})}")
                # Try flash badge as fallback
                log_dim("Trying flash badge...")
                flash_result = self.api.claim_flash_badge(self.address)
                if flash_result.get("success"):
                    flash_data = flash_result.get("data", {})
                    signature = flash_data.get("signature") or flash_data.get("data", {}).get("signature")

            if not signature:
                log_error("Could not obtain signature from backend")
                self.results["errors"].append("badge: no signature returned")
                return

            log_info(f"Got signature: {signature[:20]}...")

            # Step 2: Submit on-chain
            log_dim("Submitting claimRank on-chain...")
            tx_hash, receipt = self.chain.claim_rank_onchain(1, signature, self.private_key, self.address)

            if receipt.get("status") == 1:
                log_info(f"Badge claimed! {self._tx_tag(tx_hash)}")
                self.results["badge_claimed"] = True
            else:
                log_error(f"Badge tx reverted: {tx_hash}")
                self.results["errors"].append(f"badge_tx: reverted {tx_hash}")

        except Exception as e:
            log_error(f"Badge claim failed: {e}")
            self.results["errors"].append(f"badge: {e}")

    def _step_social_tasks(self):
        log_step("Completing social tasks")
        try:
            if self.dry_run:
                log_info("[DRY RUN] Would complete social tasks")
                return

            # First try to get task list
            tasks_result = self.api.get_tasks(self.address)
            if tasks_result.get("success"):
                tasks = tasks_result.get("data", [])
                if isinstance(tasks, dict):
                    tasks = tasks.get("tasks", tasks.get("data", []))
                log_info(f"Found {len(tasks) if isinstance(tasks, list) else '?'} tasks")
            else:
                tasks = []
                log_dim("Could not fetch task list, trying generic completion")

            # Known social task types to try
            known_tasks = [
                "twitter_follow", "twitter_retweet", "discord_join",
                "telegram_join", "telegram_group", "twitter_like",
                "youtube_subscribe", "medium_follow", "github_star",
            ]

            completed = 0

            # If we have a task list, complete each one
            if isinstance(tasks, list) and tasks:
                for task in tasks:
                    task_id = task.get("id") or task.get("taskId") or task.get("_id")
                    task_name = task.get("name") or task.get("title") or task.get("type") or task_id
                    task_status = task.get("status") or task.get("completed")

                    if task_status in ("completed", "done", True):
                        log_dim(f"  Already done: {task_name}")
                        continue

                    if self.dry_run:
                        log_info(f"  [DRY RUN] Would complete: {task_name}")
                        continue

                    result = self.api.complete_task(self.address, str(task_id))
                    if result.get("success"):
                        log_info(f"  ✔ {task_name}")
                        completed += 1
                    else:
                        log_dim(f"  ✘ {task_name}: {result}")
                    time.sleep(1)  # Rate limit
            else:
                # Try generic task completion
                for task_id in known_tasks:
                    result = self.api.complete_task(self.address, task_id)
                    if result.get("success"):
                        log_info(f"  ✔ {task_id}")
                        completed += 1
                    time.sleep(0.5)

            self.results["tasks_completed"] = completed
            log_info(f"Completed {completed} social task(s)")

        except Exception as e:
            log_error(f"Social tasks failed: {e}")
            self.results["errors"].append(f"tasks: {e}")

    def _step_claim_dacc_faucet(self):
        log_step("Claiming DACC faucet")
        try:
            if self.dry_run:
                log_info("[DRY RUN] Would claim DACC faucet")
                return

            result = self.api.claim_faucet(self.address)
            if result.get("success"):
                log_info("DACC faucet claimed!")
                self.results["dacc_faucet_claimed"] = True
            else:
                data = result.get("data") or result.get("text") or result
                log_warn(f"Faucet claim: {data}")
                # Check if it's a cooldown message
                if isinstance(data, dict) and "cooldown" in str(data).lower():
                    log_info("Faucet on cooldown — try again later")
                self.results["errors"].append(f"faucet: {data}")
        except Exception as e:
            log_error(f"Faucet claim failed: {e}")
            self.results["errors"].append(f"faucet: {e}")

    def _step_burn_for_qe(self):
        log_step(f"Burning {self.chain.w3.from_wei(self.config.burn_amount, 'ether')} DAC for QE")
        try:
            balance = self.chain.get_balance(self.address)
            if balance < self.config.burn_amount:
                log_warn(f"Insufficient balance for burn (have {balance}, need {self.config.burn_amount})")
                return

            if self.dry_run:
                log_info("[DRY RUN] Would burn DAC for QE")
                return

            tx_hash, receipt = self.chain.burn_for_qe(
                self.config.burn_amount, self.private_key, self.address
            )
            if receipt.get("status") == 1:
                log_info(f"Burned DAC → QE! {self._tx_tag(tx_hash)}")
                self.results["burn_success"] = True
            else:
                log_error(f"Burn tx reverted: {tx_hash}")
                self.results["errors"].append(f"burn: reverted {tx_hash}")
        except Exception as e:
            log_error(f"Burn failed: {e}")
            self.results["errors"].append(f"burn: {e}")

    def _step_stake_qe(self):
        log_step("Staking QE tokens")
        try:
            if self.dry_run:
                log_info("[DRY RUN] Would stake QE")
                return

            amount = self.config.stake_amount or self.config.burn_amount  # Default: same as burn

            tx_hash, receipt = self.chain.stake_qe(amount, self.private_key, self.address)
            if receipt.get("status") == 1:
                log_info(f"Staked QE! {self._tx_tag(tx_hash)}")
                self.results["stake_success"] = True
            else:
                log_error(f"Stake tx reverted: {tx_hash}")
                self.results["errors"].append(f"stake: reverted {tx_hash}")
        except Exception as e:
            log_error(f"Staking failed: {e}")
            self.results["errors"].append(f"stake: {e}")

    def _step_open_crates(self):
        log_step("Opening Quantum Crates (up to 5)")
        try:
            if self.dry_run:
                log_info("[DRY RUN] Would open 5 quantum crates")
                return

            opened = 0
            for i in range(5):
                result = self.api.open_crate(self.address)
                if result.get("success"):
                    data = result.get("data", {})
                    reward = data.get("reward") or data.get("data", {}).get("reward") or "?"
                    log_info(f"  Crate {i+1}: {reward}")
                    opened += 1
                else:
                    data = result.get("data") or result.get("text") or result
                    if "limit" in str(data).lower() or "no crate" in str(data).lower():
                        log_info(f"  No more crates available (opened {opened})")
                        break
                    elif "cooldown" in str(data).lower():
                        log_info(f"  Crates on cooldown (opened {opened})")
                        break
                    else:
                        log_warn(f"  Crate {i+1} failed: {data}")
                time.sleep(1.5)  # Rate limit between crate opens

            self.results["crates_opened"] = opened
            log_info(f"Opened {opened} quantum crate(s)")

        except Exception as e:
            log_error(f"Crate opening failed: {e}")
            self.results["errors"].append(f"crates: {e}")

    def _step_claim_fees(self):
        log_step("Checking & claiming staking fees")
        try:
            pending = self.chain.check_pending_fees(self.address)
            if pending > 0:
                log_info(f"Pending fees: {pending} wei")
                if not self.dry_run:
                    tx_hash, receipt = self.chain.claim_fees(self.private_key, self.address)
                    if receipt.get("status") == 1:
                        log_info(f"Claimed fees! {self._tx_tag(tx_hash)}")
                        self.results["fees_claimed"] = True
                    else:
                        log_error(f"Claim fees tx reverted: {tx_hash}")
                else:
                    log_info("[DRY RUN] Would claim fees")
            else:
                log_info("No pending fees")
        except Exception as e:
            log_error(f"Fees claim check failed: {e}")
            self.results["errors"].append(f"fees: {e}")


# ─── Summary Report ───────────────────────────────────────────────────────────

def print_summary(all_results: List[Dict[str, Any]], dry_run: bool = False):
    """Print colored summary report."""
    print(f"\n{C.BOLD}{C.CYAN}{'═'*56}")
    print(f"  {'DRY RUN ' if dry_run else ''}SUMMARY REPORT")
    print(f"{'═'*56}{C.RESET}\n")

    for i, results in enumerate(all_results):
        wallet_label = results.get("_address", f"Wallet #{i+1}")
        short = f"{wallet_label[:6]}...{wallet_label[-4:]}"
        print(f"  {C.MAGENTA}{C.BOLD}▸ {short}{C.RESET}")

        items = [
            ("Balance OK",       results.get("balance_ok")),
            ("Registered",       results.get("registered")),
            ("Badge Claimed",    results.get("badge_claimed")),
            ("Social Tasks",     results.get("tasks_completed", 0)),
            ("DACC Faucet",      results.get("dacc_faucet_claimed")),
            ("Burn → QE",        results.get("burn_success")),
            ("Stake QE",         results.get("stake_success")),
            ("Crates Opened",    results.get("crates_opened", 0)),
            ("Fees Claimed",     results.get("fees_claimed")),
        ]

        for label, value in items:
            if isinstance(value, bool):
                icon = f"{C.GREEN}✔{C.RESET}" if value else f"{C.RED}✘{C.RESET}"
            elif isinstance(value, int):
                icon = f"{C.GREEN}{value}{C.RESET}" if value > 0 else f"{C.DIM}0{C.RESET}"
            else:
                icon = f"{C.YELLOW}?{C.RESET}"
            print(f"    {icon} {label}")

        errors = results.get("errors", [])
        if errors:
            print(f"    {C.RED}Errors:{C.RESET}")
            for err in errors:
                print(f"      {C.DIM}• {err}{C.RESET}")

    print(f"\n{C.CYAN}{'─'*56}{C.RESET}")


# ─── Main ─────────────────────────────────────────────────────────────────────

def main():
    parser = argparse.ArgumentParser(
        description="DAC L1 Testnet Airdrop Automation Bot",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  python dac_automate.py                    # Run all tasks
  python dac_automate.py --dry-run          # Preview mode
  python dac_automate.py --cron             # Daily recurring tasks
  python dac_automate.py --generate 5       # Generate 5 new wallets
  python dac_automate.py --wallet 0xabc...  # Use specific key
        """
    )
    parser.add_argument("--dry-run", action="store_true", help="Preview actions without executing")
    parser.add_argument("--cron", action="store_true", help="Run only recurring daily tasks")
    parser.add_argument("--generate", type=int, metavar="N", help="Generate N new wallets")
    parser.add_argument("--wallet", type=str, help="Single private key to use")
    parser.add_argument("--env", type=str, help="Path to .env file")
    parser.add_argument("--verbose", "-v", action="store_true", help="Verbose debug logging")

    args = parser.parse_args()
    banner()

    # Load config
    config = Config(args.env)
    if args.cron:
        config.cron_mode = True

    # Setup logging
    logger = setup_logging(config.log_file)
    if args.verbose:
        logger.setLevel(logging.DEBUG)
        logging.getLogger().setLevel(logging.DEBUG)

    # Generate wallets mode
    if args.generate:
        log_step(f"Generating {args.generate} new wallets")
        wm = WalletManager(config, logger)
        new_wallets = wm.generate_wallets(args.generate)
        for i, w in enumerate(new_wallets):
            print(f"  {C.GREEN}Wallet #{i+1}{C.RESET}")
            print(f"    Address:      {C.BOLD}{w['address']}{C.RESET}")
            print(f"    Private Key:  {C.DIM}{w['private_key']}{C.RESET}")
        wm.save_wallets_to_env()
        print(f"\n  {C.GREEN}Saved to .env file. Keep your keys safe!{C.RESET}")
        return

    # Load wallets
    wm = WalletManager(config, logger)

    if args.wallet:
        # Use single provided key
        config.wallet_keys = [args.wallet]

    wm.load_wallets()

    if not wm.wallets:
        log_error("No wallets loaded! Set WALLET_KEYS in .env or use --wallet KEY")
        log_info("Generate new wallets: python dac_automate.py --generate 3")
        sys.exit(1)

    log_info(f"Loaded {len(wm.wallets)} wallet(s)")

    # Initialize chain connection
    log_step("Connecting to DAC L1 Testnet")
    try:
        chain = DACChain(config, logger)
        log_info(f"Connected — Chain ID {config.chain_id}")
        log_info(f"Block #{chain.w3.eth.block_number}")
    except Exception as e:
        log_error(f"Failed to connect: {e}")
        sys.exit(1)

    # Process each wallet
    all_results = []

    for idx, wallet in enumerate(wm.wallets):
        # Each wallet gets its own API session
        api = DACBackendAPI(config.backend_api, logger)

        runner = DACTaskRunner(wallet, chain, api, config, logger, dry_run=args.dry_run)

        if config.cron_mode:
            results = runner.run_cron()
        else:
            results = runner.run_all()

        results["_address"] = wallet["address"]
        all_results.append(results)

        # Delay between wallets to avoid rate limiting
        if idx < len(wm.wallets) - 1:
            time.sleep(3)

    # Print summary
    print_summary(all_results, dry_run=args.dry_run)

    # Log summary
    total_badges = sum(1 for r in all_results if r.get("badge_claimed"))
    total_tasks = sum(r.get("tasks_completed", 0) for r in all_results)
    total_crates = sum(r.get("crates_opened", 0) for r in all_results)
    total_errors = sum(len(r.get("errors", [])) for r in all_results)

    logger.info(f"Summary: {len(all_results)} wallets, {total_badges} badges, "
                f"{total_tasks} tasks, {total_crates} crates, {total_errors} errors")

    print(f"\n{C.DIM}  Log: {config.log_file}{C.RESET}")
    print(f"{C.DIM}  Time: {datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S')}{C.RESET}\n")


if __name__ == "__main__":
    main()
