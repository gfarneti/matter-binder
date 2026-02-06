# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project Overview

This is a utility script for creating Matter protocol bindings between devices in Home Assistant. It communicates directly with the Home Assistant Matter Server via WebSocket to configure Access Control Lists (ACLs) and binding tables, enabling direct device-to-device communication without going through the Home Assistant coordinator.

## Running the Script

**Prerequisites:**
```bash
pip3 install websocket-client
```

**Basic Usage:**
```bash
./matter-binding.py --from <source_node> --to <dest_node>
```

**Endpoint Specification:**
For endpoints other than 1, use the format `node:endpoint`:
```bash
./matter-binding.py --from 17:2 --to 21
```

**Custom WebSocket URL:**
By default, connects to `ws://homeassistant.local:5580/ws`. To use a different server:
```bash
./matter-binding.py --from 17 --to 21 --url ws://192.168.1.100:5580/ws
```

## Architecture

### Code Structure
The script is organized into focused, single-purpose functions:
- `MessageIDGenerator` class: Encapsulates incrementing message ID counter
- `read_attribute()` and `write_attribute()`: Reusable helper functions for all Matter attribute operations
- `update_receiver_acl()`: Phase 1 of binding process
- `create_binding()`: Phase 2 of binding process
- `bind_nodes()`: Main orchestration function

### WebSocket Communication Pattern
The script uses a synchronous request-response pattern over WebSocket:
1. Connects to configurable WebSocket URL (default: `ws://homeassistant.local:5580/ws`)
2. Receives initial message containing `fabric_id`
3. Creates `MessageIDGenerator` instance for managing message IDs
4. All subsequent commands use incrementing `message_id` and await immediate JSON responses
5. Commands are: `read_attribute` and `write_attribute`

### Two-Phase Binding Process

**Phase 1: Update Receiver ACL** (`update_receiver_acl()` at line 149)
- Reads ACL from receiver node at attribute path `0/31/0` (cluster 31 = Access Control cluster)
- Creates/updates ACL entry with:
  - `privilege`: 3 (PRIVILEGE_OPERATE)
  - `authMode`: 2 (AUTH_MODE_CASE - Certificate Authenticated Session Establishment)
  - `subjects`: List containing sender node ID
  - `targets`: None (all targets allowed)
- Uses `matches_acl_entry()` to find existing entries matching all fields except subjects
- Reuses existing ACL entry if found (only adds sender to subjects list)
- Writes updated ACL back to receiver via `write_attribute()`

**Phase 2: Create Binding** (`create_binding()` at line 213)
- Reads binding table from sender node at attribute path `{endpoint}/30/0` (cluster 30 = Binding cluster)
- Creates new binding entry with:
  - Sender node ID and endpoint
  - Receiver node ID and endpoint
  - `cluster`: None (binds all compatible clusters)
- Uses `normalize_dict()` for comparison (filters None values)
- Skips if identical binding already exists
- Writes updated binding table back to sender via `write_attribute()`

### Constants and Data Structures
The script uses named constants for Matter protocol values:
- **Cluster IDs**: `CLUSTER_ACCESS_CONTROL = 31`, `CLUSTER_BINDING = 30`
- **Privileges**: `PRIVILEGE_OPERATE = 3`
- **Auth Modes**: `AUTH_MODE_CASE = 2`

Matter TLV tag IDs are stored as strings in dictionaries:
- **ACL_KEYS**: privilege (1), authMode (2), subjects (3), targets (4), fabricIndex (254)
- **BINDING_KEYS**: node (1), endpoint (3), cluster (4), fabricIndex (254)

### Error Handling
The script implements multi-layered error handling:
- `raise_on_error()`: Checks all Matter protocol responses for error codes
- `bind_nodes()`: Catches and categorizes exceptions:
  - `websocket.WebSocketException`: Connection issues
  - `ValueError`: Matter protocol errors (including fabric_id validation)
  - Generic `Exception`: Unexpected errors
- All errors print to stderr and exit with code 1

## Home Assistant Setup

Before running, expose the Matter Server WebSocket port:
1. Navigate to Add-Ons → Matter Server → Config → Network
2. Add port `5580`
3. **Important:** Close this port when done for security

## Limitations

- No unbinding support (script is create-only)
- Binds all compatible commands between source and receiver (no selective binding)
- Tested superficially; use at own risk
- This is a temporary solution until Home Assistant adds native binding support
