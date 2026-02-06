#!/usr/bin/env python3

import argparse
import json
import sys
import websocket

# Matter protocol cluster IDs
CLUSTER_ACCESS_CONTROL = 31
CLUSTER_BINDING = 30

# Matter ACL privilege levels
PRIVILEGE_OPERATE = 3

# Matter auth modes
AUTH_MODE_CASE = 2  # Certificate Authenticated Session Establishment

# Matter TLV tag IDs for ACL attributes
ACL_KEYS = {
    "privilege": "1",
    "authMode": "2",
    "subjects": "3",
    "targets": "4",
    "fabricIndex": "254"
}

# Matter TLV tag IDs for Binding attributes
BINDING_KEYS = {
    "node": "1",
    "endpoint": "3",
    "cluster": "4",
    "fabricIndex": "254"
}

# Default endpoint if not specified
DEFAULT_ENDPOINT = 1

# Default WebSocket URL for Home Assistant Matter Server
DEFAULT_WS_URL = "ws://homeassistant.local:5580/ws"


class MessageIDGenerator:
    """Generates incrementing message IDs for WebSocket commands."""

    def __init__(self):
        self._counter = 0

    def next(self):
        self._counter += 1
        return str(self._counter)


def raise_on_error(response):
    """Raise ValueError if the response contains an error code."""
    if "error_code" in response:
        error_msg = f"Error {response['error_code']}"
        if "details" in response:
            error_msg += f": {response['details']}"
        raise ValueError(error_msg)


def normalize_dict(d):
    """Remove None values from dictionary for comparison."""
    return {k: v for k, v in d.items() if v is not None}


def matches_acl_entry(entry, reference, exclude_subjects=True):
    """
    Check if an ACL entry matches the reference entry.

    Args:
        entry: The ACL entry to check
        reference: The reference entry to match against
        exclude_subjects: If True, skip matching the subjects field

    Returns:
        True if all non-None fields in reference match the entry
    """
    subjects_key = ACL_KEYS["subjects"]
    for key in reference:
        if exclude_subjects and key == subjects_key:
            continue
        if entry.get(str(key)) != reference.get(str(key)):
            return False
    return True


def find_matching_acl_entries(entries, reference):
    """Find all ACL entries that match the reference (excluding subjects)."""
    return [entry for entry in entries if matches_acl_entry(entry, reference)]


def read_attribute(ws, msg_id_gen, node_id, attribute_path):
    """
    Read an attribute from a Matter node.

    Args:
        ws: WebSocket connection
        msg_id_gen: Message ID generator
        node_id: Target node ID
        attribute_path: Attribute path string (e.g., "0/31/0")

    Returns:
        The response data dictionary
    """
    message = {
        "message_id": msg_id_gen.next(),
        "command": "read_attribute",
        "args": {
            "node_id": node_id,
            "attribute_path": attribute_path
        }
    }
    ws.send(json.dumps(message))
    response = json.loads(ws.recv())
    raise_on_error(response)
    return response


def write_attribute(ws, msg_id_gen, node_id, attribute_path, value):
    """
    Write an attribute to a Matter node.

    Args:
        ws: WebSocket connection
        msg_id_gen: Message ID generator
        node_id: Target node ID
        attribute_path: Attribute path string (e.g., "0/31/0")
        value: The value to write

    Returns:
        The response data dictionary
    """
    message = {
        "message_id": msg_id_gen.next(),
        "command": "write_attribute",
        "args": {
            "node_id": node_id,
            "attribute_path": attribute_path,
            "value": value
        }
    }
    ws.send(json.dumps(message))
    response = json.loads(ws.recv())
    raise_on_error(response)
    return response


def update_receiver_acl(ws, msg_id_gen, fabric_id, sender, receiver):
    """
    Update the receiver's ACL to allow the sender to communicate with it.

    This function reads the existing ACL, adds or updates an entry to grant
    the sender OPERATE privilege, and writes it back.

    Args:
        ws: WebSocket connection
        msg_id_gen: Message ID generator
        fabric_id: Matter fabric ID
        sender: Dict with 'node' and 'endpoint' keys for the sender
        receiver: Dict with 'node' and 'endpoint' keys for the receiver
    """
    print("Updating receiver ACL...")

    # Read the existing ACL (cluster 31, attribute 0)
    acl_path = f"0/{CLUSTER_ACCESS_CONTROL}/0"
    acl_data = read_attribute(ws, msg_id_gen, receiver["node"], acl_path)

    # Validate response structure
    if "result" not in acl_data or acl_path not in acl_data["result"]:
        raise ValueError(f"Missing ACL data in response for path {acl_path}")

    acl_list = acl_data["result"][acl_path]

    # Create the ACL entry we want to add/update
    new_entry = {
        ACL_KEYS["fabricIndex"]: fabric_id,
        ACL_KEYS["privilege"]: PRIVILEGE_OPERATE,
        ACL_KEYS["authMode"]: AUTH_MODE_CASE,
        ACL_KEYS["subjects"]: [sender["node"]],
        ACL_KEYS["targets"]: None
    }

    # Find matching entries (excluding subjects field)
    matching_entries = find_matching_acl_entries(acl_list, new_entry)

    updated = False
    if matching_entries:
        # Check if any matching entry already contains our sender
        for entry in matching_entries:
            if sender["node"] not in entry[ACL_KEYS["subjects"]]:
                # Add sender to the subjects list
                entry[ACL_KEYS["subjects"]].append(sender["node"])
                print("  Expanding existing ACL entry")
                updated = True
                break
        else:
            # Sender already in subjects list
            print("  No ACL update needed (sender already authorized)")
            return
    else:
        # No matching entry found, append a new one
        acl_list.append(new_entry)
        print("  Adding new ACL entry")
        updated = True

    if updated:
        # Write the updated ACL back
        write_attribute(ws, msg_id_gen, receiver["node"], acl_path, acl_list)
        print("  ACL updated successfully")


def create_binding(ws, msg_id_gen, fabric_id, sender, receiver):
    """
    Create a binding from sender to receiver.

    This function reads the sender's binding table, adds a new binding entry
    if it doesn't exist, and writes it back.

    Args:
        ws: WebSocket connection
        msg_id_gen: Message ID generator
        fabric_id: Matter fabric ID
        sender: Dict with 'node' and 'endpoint' keys for the sender
        receiver: Dict with 'node' and 'endpoint' keys for the receiver
    """
    print("Creating binding...")

    # Read existing bindings (cluster 30, attribute 0)
    binding_path = f"{sender['endpoint']}/{CLUSTER_BINDING}/0"
    bindings_data = read_attribute(ws, msg_id_gen, sender["node"], binding_path)

    binding_list = bindings_data.get("result", {}).get(binding_path, [])

    # Create the binding entry we want to add
    new_binding = {
        BINDING_KEYS["fabricIndex"]: fabric_id,
        BINDING_KEYS["node"]: receiver["node"],
        BINDING_KEYS["endpoint"]: receiver["endpoint"],
        BINDING_KEYS["cluster"]: None  # Bind all compatible clusters
    }

    # Check if this binding already exists
    if any(normalize_dict(new_binding) == normalize_dict(binding) for binding in binding_list):
        print("  Binding already exists, no update needed")
        return

    # Add the new binding
    binding_list.append(new_binding)
    write_attribute(ws, msg_id_gen, sender["node"], binding_path, binding_list)
    print("  Binding created successfully")


def bind_nodes(url, sender, receiver):
    """
    Bind two Matter nodes together.

    This establishes a direct binding from the sender to the receiver by:
    1. Updating the receiver's ACL to authorize the sender
    2. Adding a binding entry in the sender's binding table

    Args:
        url: WebSocket URL for the Matter server
        sender: Dict with 'node' and 'endpoint' keys for the sender
        receiver: Dict with 'node' and 'endpoint' keys for the receiver
    """
    try:
        ws = websocket.create_connection(url)
        print(f"Connected to {url}")

        # Read initial message containing fabric_id
        initial_message = ws.recv()
        initial_data = json.loads(initial_message)
        fabric_id = initial_data.get("fabric_id")

        if fabric_id is None:
            raise ValueError("No fabric_id received from Matter server")

        print(f"Fabric ID: {fabric_id}")
        print(f"Binding: Node {sender['node']} Endpoint {sender['endpoint']} -> Node {receiver['node']} Endpoint {receiver['endpoint']}")
        print()

        msg_id_gen = MessageIDGenerator()

        # Phase 1: Update receiver's ACL
        update_receiver_acl(ws, msg_id_gen, fabric_id, sender, receiver)
        print()

        # Phase 2: Create binding on sender
        create_binding(ws, msg_id_gen, fabric_id, sender, receiver)
        print()

        print("Binding operation completed successfully!")
        ws.close()

    except websocket.WebSocketException as e:
        print(f"WebSocket error: {e}", file=sys.stderr)
        sys.exit(1)
    except ValueError as e:
        print(f"Matter protocol error: {e}", file=sys.stderr)
        sys.exit(1)
    except Exception as e:
        print(f"Unexpected error: {e}", file=sys.stderr)
        sys.exit(1)


def parse_node_arg(arg):
    """
    Parse a node argument into a dictionary with 'node' and 'endpoint'.

    Format: "node" or "node:endpoint"
    Default endpoint is 1 if not specified.

    Args:
        arg: String in format "node" or "node:endpoint"

    Returns:
        Dict with 'node' and 'endpoint' keys

    Raises:
        ValueError: If the format is invalid
    """
    parts = arg.split(":")
    if len(parts) == 1:
        return {"node": int(parts[0]), "endpoint": DEFAULT_ENDPOINT}
    elif len(parts) == 2:
        return {"node": int(parts[0]), "endpoint": int(parts[1])}
    else:
        raise ValueError(f"Invalid node argument: {arg}. Expected format: 'node' or 'node:endpoint'")


def main():
    """Main entry point for the Matter binding script."""
    parser = argparse.ArgumentParser(
        description="Create Matter protocol bindings between devices in Home Assistant.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  %(prog)s --from 17 --to 21
    Bind node 17 endpoint 1 to node 21 endpoint 1

  %(prog)s --from 17:2 --to 21
    Bind node 17 endpoint 2 to node 21 endpoint 1

  %(prog)s --from 17:2 --to 21:3
    Bind node 17 endpoint 2 to node 21 endpoint 3

Note: The Matter Server WebSocket port (5580) must be exposed in
Home Assistant before running this script.
        """
    )

    parser.add_argument(
        "--from",
        dest="from_node",
        required=True,
        help="Sender node in format 'node' or 'node:endpoint' (default endpoint=1)"
    )
    parser.add_argument(
        "--to",
        required=True,
        help="Receiver node in format 'node' or 'node:endpoint' (default endpoint=1)"
    )
    parser.add_argument(
        "--url",
        default=DEFAULT_WS_URL,
        help=f"Matter server WebSocket URL (default: {DEFAULT_WS_URL})"
    )

    args = parser.parse_args()

    try:
        sender = parse_node_arg(args.from_node)
        receiver = parse_node_arg(args.to)
    except ValueError as e:
        parser.error(str(e))

    bind_nodes(args.url, sender, receiver)


if __name__ == "__main__":
    main()
