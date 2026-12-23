# 오케스트레이션 시험용 임시 이미지. 팀 실행 이미지(WBS 4.2-a)가 나오면 교체한다.
# 만들기: docker build -t lhr-test-runtime:0.1 modules/LHR/docker/test-runtime
FROM python:3.12-slim

# 실행할 때는 인터넷이 끊기므로 필요한 패키지를 미리 넣는다.
COPY requirements.txt /tmp/requirements.txt
RUN pip install --no-cache-dir -r /tmp/requirements.txt

# 작업 폴더에 __pycache__와 .pytest_cache가 생기지 않게 한다.
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTEST_ADDOPTS="-p no:cacheprovider"

WORKDIR /workspace
