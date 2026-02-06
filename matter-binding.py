#!/usr/bin/env python3

import argparse
import json
import sys
import websocket

# Matter protocol cluster IDs
CLUSTER_DESCRIPTOR = 29
CLUSTER_BINDING = 30
CLUSTER_ACCESS_CONTROL = 31
CLUSTER_BASIC_INFORMATION = 40

# Descriptor cluster attributes
ATTR_DEVICE_TYPE_LIST = 0
ATTR_SERVER_LIST = 1
ATTR_CLIENT_LIST = 2
ATTR_PARTS_LIST = 3

# Basic Information cluster attributes
ATTR_NODE_LABEL = 5
ATTR_VENDOR_NAME = 1
ATTR_PRODUCT_NAME = 3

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


def read_attribute(ws, msg_id_gen, node_id, attribute_path, silent=False):
    """
    Read an attribute from a Matter node.

    Args:
        ws: WebSocket connection
        msg_id_gen: Message ID generator
        node_id: Target node ID
        attribute_path: Attribute path string (e.g., "0/31/0")
        silent: If True, return None on error instead of raising

    Returns:
        The response data dictionary, or None if silent=True and reading fails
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

    if "error_code" in response:
        if silent:
            return None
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


def extract_value(data, path):
    """Extract value from response data, handling various formats."""
    if not data:
        return None

    value = data.get(path)
    if value is None:
        return None

    # Handle dict wrapper
    if isinstance(value, dict) and "value" in value:
        return value["value"]

    return value


def get_device_info(ws, msg_id_gen, node_id, endpoint):
    """
    Get comprehensive information about a Matter device.

    Args:
        ws: WebSocket connection
        msg_id_gen: Message ID generator
        node_id: Node ID
        endpoint: Endpoint number

    Returns:
        Dict with device information
    """
    info = {
        "node_label": None,
        "vendor_name": None,
        "product_name": None,
        "device_types": []
    }

    # Try to read NodeLabel from Basic Information cluster
    label_path = f"{endpoint}/{CLUSTER_BASIC_INFORMATION}/{ATTR_NODE_LABEL}"
    response = read_attribute(ws, msg_id_gen, node_id, label_path, silent=True)
    if response and "result" in response:
        info["node_label"] = extract_value(response["result"], label_path)

    # Try to read VendorName
    vendor_path = f"{endpoint}/{CLUSTER_BASIC_INFORMATION}/{ATTR_VENDOR_NAME}"
    response = read_attribute(ws, msg_id_gen, node_id, vendor_path, silent=True)
    if response and "result" in response:
        info["vendor_name"] = extract_value(response["result"], vendor_path)

    # Try to read ProductName
    product_path = f"{endpoint}/{CLUSTER_BASIC_INFORMATION}/{ATTR_PRODUCT_NAME}"
    response = read_attribute(ws, msg_id_gen, node_id, product_path, silent=True)
    if response and "result" in response:
        info["product_name"] = extract_value(response["result"], product_path)

    # Read DeviceTypeList from Descriptor cluster
    device_type_path = f"{endpoint}/{CLUSTER_DESCRIPTOR}/{ATTR_DEVICE_TYPE_LIST}"
    response = read_attribute(ws, msg_id_gen, node_id, device_type_path, silent=True)
    if response and "result" in response:
        device_types = extract_value(response["result"], device_type_path)
        if device_types:
            info["device_types"] = device_types

    return info


def get_device_type_name(device_type_id):
    """Return human-readable name for Matter device type IDs."""
    # Extract the device type ID (could be int or dict)
    if isinstance(device_type_id, dict):
        dt_id = device_type_id.get("deviceType") or device_type_id.get("type")
    else:
        dt_id = device_type_id

    device_types = {
        # Lighting devices
        256: "On/Off Light",
        257: "Dimmable Light",
        258: "Color Temperature Light",
        259: "Extended Color Light",

        # Plugs and switches
        266: "On/Off Plug-in Unit",
        267: "Dimmable Plug-in Unit",

        # Switches and controls
        15: "Generic Switch",
        259: "Control Bridge",
        2128: "Wall Switch",

        # Sensors
        21: "Contact Sensor",
        262: "Occupancy Sensor",
        770: "Temperature Sensor",
        773: "Humidity Sensor",

        # Other common types
        10: "Door Lock",
        14: "Scene Selector",
        17: "Root Node",
        22: "Aggregator",
    }

    name = device_types.get(dt_id, f"Unknown Type ({dt_id})")
    return name


def get_supported_clusters(ws, msg_id_gen, node_id, endpoint):
    """
    Get the list of clusters supported by a device endpoint.

    Args:
        ws: WebSocket connection
        msg_id_gen: Message ID generator
        node_id: Node ID
        endpoint: Endpoint number

    Returns:
        Dict with 'server' and 'client' lists of cluster IDs, or None if unavailable
    """
    # Read ServerList from Descriptor cluster (29)
    server_path = f"{endpoint}/{CLUSTER_DESCRIPTOR}/{ATTR_SERVER_LIST}"
    server_response = read_attribute(ws, msg_id_gen, node_id, server_path, silent=True)

    # Read ClientList from Descriptor cluster (29)
    client_path = f"{endpoint}/{CLUSTER_DESCRIPTOR}/{ATTR_CLIENT_LIST}"
    client_response = read_attribute(ws, msg_id_gen, node_id, client_path, silent=True)

    result = {"server": [], "client": []}

    if server_response and "result" in server_response:
        result["server"] = server_response["result"].get(server_path, [])

    if client_response and "result" in client_response:
        result["client"] = client_response["result"].get(client_path, [])

    return result if (result["server"] or result["client"]) else None


def interrogate_device(ws, msg_id_gen, node_id, endpoint, role):
    """
    Interrogate a device and print its characteristics.

    Args:
        ws: WebSocket connection
        msg_id_gen: Message ID generator
        node_id: Node ID
        endpoint: Endpoint number
        role: "Sender" or "Receiver" for display purposes

    Returns:
        Dict with device capabilities
    """
    print(f"\n{'=' * 60}")
    print(f"{role} Device: Node {node_id}, Endpoint {endpoint}")
    print(f"{'=' * 60}")

    # Get comprehensive device info
    device_info = get_device_info(ws, msg_id_gen, node_id, endpoint)

    # Display device identification
    print(f"\nDevice Identification:")
    if device_info["product_name"]:
        print(f"  Product: {device_info['product_name']}")
    if device_info["vendor_name"]:
        print(f"  Vendor: {device_info['vendor_name']}")
    if device_info["node_label"]:
        print(f"  Label: {device_info['node_label']}")

    if device_info["device_types"]:
        print(f"\n  Device Types:")
        for dt in device_info["device_types"]:
            type_name = get_device_type_name(dt)
            print(f"    - {type_name}")
            # Show raw data if it's a dict
            if isinstance(dt, dict):
                print(f"      (Raw: {dt})")

    if not any([device_info["product_name"], device_info["vendor_name"],
                device_info["node_label"], device_info["device_types"]]):
        print(f"  (No identification information available)")

    # Get supported clusters
    clusters = get_supported_clusters(ws, msg_id_gen, node_id, endpoint)

    capabilities = {
        "device_info": device_info,
        "supports_binding": False,
        "supports_acl": False,
        "server_clusters": [],
        "client_clusters": []
    }

    if clusters:
        capabilities["server_clusters"] = clusters["server"]
        capabilities["client_clusters"] = clusters["client"]

        print(f"\nServer Clusters (clusters this device implements):")
        if clusters["server"]:
            for cluster_id in clusters["server"]:
                cluster_name = get_cluster_name(cluster_id)
                print(f"  - {cluster_id}: {cluster_name}")
                if cluster_id == CLUSTER_BINDING:
                    capabilities["supports_binding"] = True
                if cluster_id == CLUSTER_ACCESS_CONTROL:
                    capabilities["supports_acl"] = True
        else:
            print("  (none found)")

        print(f"\nClient Clusters (clusters this device can control):")
        if clusters["client"]:
            for cluster_id in clusters["client"]:
                cluster_name = get_cluster_name(cluster_id)
                print(f"  - {cluster_id}: {cluster_name}")
        else:
            print("  (none found)")

    else:
        print("\n⚠ WARNING: Could not read cluster information from this device")
        print("  The device may not support the Descriptor cluster or is unreachable")

    # Check specific capabilities based on role
    print(f"\n{role} Capabilities:")
    if role == "Sender":
        if capabilities["supports_binding"]:
            print(f"  ✓ Supports Binding cluster ({CLUSTER_BINDING}) - CAN act as binding source")
        else:
            print(f"  ✗ Does NOT support Binding cluster ({CLUSTER_BINDING}) - CANNOT act as binding source")
            print(f"    This device cannot create bindings to other devices")

    elif role == "Receiver":
        if capabilities["supports_acl"]:
            print(f"  ✓ Supports Access Control cluster ({CLUSTER_ACCESS_CONTROL}) - CAN receive bindings")
        else:
            print(f"  ✗ Does NOT support Access Control cluster ({CLUSTER_ACCESS_CONTROL}) - CANNOT receive bindings")
            print(f"    This device may not accept direct bindings from other devices")

    return capabilities


def get_cluster_name(cluster_id):
    """Return a human-readable name for common cluster IDs."""
    cluster_names = {
        3: "Identify",
        4: "Groups",
        5: "Scenes",
        6: "On/Off",
        8: "Level Control",
        CLUSTER_DESCRIPTOR: "Descriptor",
        CLUSTER_BINDING: "Binding",
        CLUSTER_ACCESS_CONTROL: "Access Control",
        CLUSTER_BASIC_INFORMATION: "Basic Information",
        48: "General Commissioning",
        49: "Network Commissioning",
        50: "Diagnostic Logs",
        51: "General Diagnostics",
        54: "Administrator Commissioning",
        60: "Operational Credentials",
        62: "Group Key Management",
        768: "Color Control",
        1024: "Switch",
        1030: "Occupancy Sensing",
        1794: "Electrical Measurements",
    }
    return cluster_names.get(cluster_id, "Unknown")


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
    1. Interrogating both devices to verify capabilities
    2. Updating the receiver's ACL to authorize the sender
    3. Adding a binding entry in the sender's binding table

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
        print(f"\nAttempting to bind:")
        print(f"  Source: Node {sender['node']} Endpoint {sender['endpoint']}")
        print(f"  Target: Node {receiver['node']} Endpoint {receiver['endpoint']}")

        msg_id_gen = MessageIDGenerator()

        # Phase 0: Interrogate devices
        print(f"\n{'#' * 60}")
        print("DEVICE INTERROGATION")
        print(f"{'#' * 60}")

        sender_caps = interrogate_device(ws, msg_id_gen, sender["node"], sender["endpoint"], "Sender")
        receiver_caps = interrogate_device(ws, msg_id_gen, receiver["node"], receiver["endpoint"], "Receiver")

        # Check if binding is possible
        print(f"\n{'=' * 60}")
        print("BINDING FEASIBILITY CHECK")
        print(f"{'=' * 60}")

        warnings = []
        can_proceed = True

        if not sender_caps["supports_binding"]:
            warnings.append(f"⚠ CRITICAL: Sender does not support Binding cluster ({CLUSTER_BINDING})")
            can_proceed = False

        if not receiver_caps["supports_acl"]:
            warnings.append(f"⚠ WARNING: Receiver does not support Access Control cluster ({CLUSTER_ACCESS_CONTROL})")
            warnings.append(f"  The receiver may not accept the binding (will try anyway)")

        if warnings:
            print("\nIssues detected:")
            for warning in warnings:
                print(warning)
        else:
            print("✓ Both devices appear to support the required clusters")

        if not can_proceed:
            print("\n✗ CANNOT PROCEED: Sender device lacks required Binding cluster support")
            ws.close()
            sys.exit(1)

        # Ask user if they want to proceed
        print(f"\n{'=' * 60}")
        print("Ready to proceed with binding operation")
        print(f"{'=' * 60}")

        # Phase 1: Update receiver's ACL
        print()
        update_receiver_acl(ws, msg_id_gen, fabric_id, sender, receiver)

        # Phase 2: Create binding on sender
        print()
        create_binding(ws, msg_id_gen, fabric_id, sender, receiver)

        print(f"\n{'=' * 60}")
        print("✓ Binding operation completed successfully!")
        print(f"{'=' * 60}")
        ws.close()

    except websocket.WebSocketException as e:
        print(f"\n✗ WebSocket error: {e}", file=sys.stderr)
        sys.exit(1)
    except ValueError as e:
        print(f"\n✗ Matter protocol error: {e}", file=sys.stderr)
        sys.exit(1)
    except Exception as e:
        print(f"\n✗ Unexpected error: {e}", file=sys.stderr)
        import traceback
        traceback.print_exc()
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
