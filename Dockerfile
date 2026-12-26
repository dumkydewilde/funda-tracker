
# Use an official Python runtime as a parent image
FROM python:3.12-slim

# Set environment variables for the database
ENV HOST=<your_host>
ENV USER=<your_user>
ENV PASSWORD=<your_password>

RUN apt-get update &&  apt-get -y install libpq-dev gcc

# Set the working directory in the container
WORKDIR /usr/src/app

# Copy the current directory contents into the container at /usr/src/app
COPY . .

# Install any needed packages specified in requirements.txt
RUN pip install . --no-cache-dir 

ENV AREAS="1012,52.373,4.893 3511,52.092,5.118"
ENV START_AFTER_ID=8269000

# Define the command to run the application
CMD ["sh", "-c", "python -m fundatracker --start_after_id $START_AFTER_ID $(printf -- '--area %s ' $AREAS)"]
