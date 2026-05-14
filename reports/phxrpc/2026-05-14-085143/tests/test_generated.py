
# test_codegen.py
import os
import subprocess
import pytest

@pytest.fixture
def valid_proto_file(tmp_path):
    proto_content = """
    syntax = "proto3";
    service TestService {
        rpc Method1 (Request1) returns (Response1);
        rpc Method2 (Request2) returns (Response2);
    }
    message Request1 {}
    message Response1 {}
    message Request2 {}
    message Response2 {}
    """
    proto_path = tmp_path / "test.proto"
    proto_path.write_text(proto_content)
    return proto_path

@pytest.fixture
def invalid_proto_file(tmp_path):
    proto_path = tmp_path / "invalid.proto"
    proto_path.write_text("invalid proto content")
    return proto_path

@pytest.fixture
def empty_service_proto(tmp_path):
    proto_content = """
    syntax = "proto3";
    service EmptyService {}
    """
    proto_path = tmp_path / "empty.proto"
    proto_path.write_text(proto_content)
    return proto_path

def test_client_code_generation(valid_proto_file, tmp_path):
    """Verify client stub generation from valid proto definition (CG-01)"""
    output_dir = tmp_path / "output"
    output_dir.mkdir()
    
    cmd = ["phxrpc_generator", "-f", str(valid_proto_file), "-d", str(output_dir)]
    result = subprocess.run(cmd, capture_output=True, text=True)
    
    assert result.returncode == 0
    assert (output_dir / "client_stub.h").exists()
    assert (output_dir / "client_stub.cpp").exists()
    
    with open(output_dir / "client_stub.h") as f:
        content = f.read()
        assert "Method1" in content
        assert "Method2" in content
        assert "BSD 3-Clause License" in content

def test_invalid_proto_handling(invalid_proto_file, tmp_path):
    """Test invalid proto file handling (CG-02)"""
    output_dir = tmp_path / "output"
    output_dir.mkdir()
    
    cmd = ["phxrpc_generator", "-f", str(invalid_proto_file), "-d", str(output_dir)]
    result = subprocess.run(cmd, capture_output=True, text=True)
    
    assert result.returncode != 0
    assert "syntax error" in result.stderr.lower()

def test_server_code_generation(valid_proto_file, tmp_path):
    """Verify server skeleton generation (CG-03)"""
    output_dir = tmp_path / "output"
    output_dir.mkdir()
    
    cmd = ["phxrpc_generator", "-f", str(valid_proto_file), "-d", str(output_dir)]
    subprocess.run(cmd, check=True)
    
    with open(output_dir / "server_stub.h") as f:
        content = f.read()
        assert "virtual int Method1" in content
        assert "virtual int Method2" in content
        assert "class TestService : public phxrpc::BaseService" in content

def test_empty_service_generation(empty_service_proto, tmp_path):
    """Test boundary case - empty service (CG-04)"""
    output_dir = tmp_path / "output"
    output_dir.mkdir()
    
    cmd = ["phxrpc_generator", "-f", str(empty_service_proto), "-d", str(output_dir)]
    subprocess.run(cmd, check=True)
    
    assert (output_dir / "server_stub.h").exists()
    with open(output_dir / "server_stub.h") as f:
        content = f.read()
        assert "class EmptyService : public phxrpc::BaseService" in content
        assert "virtual" not in content  # No methods should be present
